"""Bound JSON request bodies before FastAPI parses them; suppress private caching."""

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import BoundedSemaphore, Lock
from time import monotonic

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from dataguard.auth.service import AccessError
from dataguard.ingestion.types import MAX_FILE_BYTES, MAX_MAPPING_BYTES
from dataguard.strict_json import loads_strict

DEFAULT_LIMIT = 512 * 1024
AUTH_LIMIT = 8 * 1024
UPLOAD_LIMIT = 4 * ((MAX_FILE_BYTES + 2) // 3) + MAX_MAPPING_BYTES + 64 * 1024


class RequestGuard:
    def __init__(self, app: ASGIApp):
        self.app = app
        self.body_slots = asyncio.Semaphore(4)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def secured_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() not in {b"cache-control", b"x-content-type-options"}
                ]
                headers.extend(
                    [(b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff")]
                )
                message = {**message, "headers": headers}
            await send(message)

        async def error(status: int, code: str, text: str) -> None:
            await JSONResponse({"error": code, "message": text}, status_code=status)(
                scope, receive, secured_send
            )

        if scope["method"] not in ("POST", "PUT", "PATCH", "DELETE"):
            await self.app(scope, receive, secured_send)
            return
        path = scope["path"]
        limit = AUTH_LIMIT if path.startswith("/v1/auth/") else DEFAULT_LIMIT
        if scope["method"] == "POST" and path.endswith(("/submissions", "/preview", "/jobs")):
            limit = UPLOAD_LIMIT
        headers = scope.get("headers", [])
        lengths = [value for key, value in headers if key == b"content-length"]
        declared = None
        if lengths:
            if len(lengths) != 1 or not lengths[0].isdigit() or len(lengths[0]) > 12:
                await error(400, "invalid_length", "Invalid content length")
                return
            declared = int(lengths[0])
            if declared > limit:
                await error(413, "body_too_large", "Request exceeds the body-size limit")
                return
        encodings = [value for key, value in headers if key == b"content-encoding"]
        if any(value.lower() != b"identity" for value in encodings):
            await error(415, "unsupported_encoding", "Compressed request bodies are not supported")
            return
        if self.body_slots.locked():
            await error(503, "busy", "Request capacity exhausted; retry later")
            return
        async with self.body_slots:
            body = bytearray()
            try:
                async with asyncio.timeout(30):
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            return
                        chunk = message.get("body", b"")
                        if len(body) + len(chunk) > limit:
                            await error(
                                413, "body_too_large", "Request exceeds the body-size limit"
                            )
                            return
                        body.extend(chunk)
                        if not message.get("more_body", False):
                            break
            except TimeoutError:
                await error(408, "body_timeout", "Request body timed out")
                return
            if declared is not None and declared != len(body):
                await error(400, "invalid_length", "Request length does not match its body")
                return
            if body:
                content_types = [value for key, value in headers if key == b"content-type"]
                if (
                    len(content_types) != 1
                    or content_types[0].split(b";", 1)[0].strip().lower() != b"application/json"
                ):
                    await error(415, "unsupported_media_type", "Use application/json")
                    return
                # Parse the raw bounded body before FastAPI discards duplicate keys.
                # Never echo the offending key/value, password or uploaded bytes.
                try:
                    await run_in_threadpool(loads_strict, bytes(body))
                except (ValueError, RecursionError):
                    await error(422, "invalid_request", "Request requires unambiguous UTF-8 JSON")
                    return
            sent = False

            async def replay() -> Message:
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": bytes(body), "more_body": False}
                return await receive()

            await self.app(scope, replay, secured_send)


class LoginGate:
    """Bounded per-process KDF concurrency and attempt budget, no unbounded IP map."""

    def __init__(self, maximum: int, clock: Callable[[], float] = monotonic):
        self.maximum, self.clock = maximum, clock
        self.started, self.count = clock(), 0
        self.lock = Lock()
        self.slots = BoundedSemaphore(4)

    @contextmanager
    def attempt(self) -> Iterator[None]:
        with self.lock:
            current = self.clock()
            if current - self.started >= 60:
                self.started, self.count = current, 0
            if self.count >= self.maximum:
                raise AccessError(
                    429, "rate_limited", "Too many authentication attempts; retry later"
                )
            self.count += 1
        if not self.slots.acquire(blocking=False):
            raise AccessError(429, "rate_limited", "Authentication capacity exhausted; retry later")
        try:
            yield
        finally:
            self.slots.release()
