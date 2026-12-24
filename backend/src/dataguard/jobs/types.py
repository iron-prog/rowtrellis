"""Public request schemas and the smaller durable task representation."""

from typing import Annotated, Any, Literal, cast
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from dataguard.ingestion.types import MAX_FILE_BYTES, FeedMode, MappingSpec

JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UploadTask(Strict):
    kind: Literal["ingest"]
    dataset_id: UUID
    filename: str = Field(min_length=1, max_length=255)
    mapping: MappingSpec
    feed_mode: FeedMode
    file_base64: str = Field(min_length=1, max_length=4 * ((MAX_FILE_BYTES + 2) // 3))


class IngestTask(Strict):
    kind: Literal["ingest"]
    dataset_id: UUID
    filename: str = Field(min_length=1, max_length=255)
    mapping: MappingSpec
    feed_mode: FeedMode
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ValidateTask(Strict):
    kind: Literal["validate"]
    submission_id: UUID
    contract_id: UUID


class ProcessTask(Strict):
    kind: Literal["process"]
    submission_id: UUID
    contract_id: UUID


class CompareTask(Strict):
    kind: Literal["compare"]
    run_id: UUID
    snapshot_id: UUID | None = None
    reference_id: UUID | None = None

    @model_validator(mode="after")
    def baseline(self) -> "CompareTask":
        if self.snapshot_id is not None and self.reference_id is not None:
            raise ValueError("Choose one comparison baseline")
        return self


class ApproveTask(Strict):
    kind: Literal["approve"]
    comparison_id: UUID
    note: str | None = Field(default=None, max_length=2000)
    acknowledge_warnings: bool = False


StoredTask = Annotated[
    IngestTask | ValidateTask | ProcessTask | CompareTask | ApproveTask,
    Field(discriminator="kind"),
]
RequestTask = Annotated[
    UploadTask | ValidateTask | ProcessTask | CompareTask | ApproveTask,
    Field(discriminator="kind"),
]
stored_task: TypeAdapter[StoredTask] = TypeAdapter(cast(Any, StoredTask))


class JobRequest(Strict):
    request_id: UUID
    task: RequestTask
    run_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def no_scheduled_approval(self) -> "JobRequest":
        if isinstance(self.task, ApproveTask) and self.run_at is not None:
            raise ValueError("Approval requires an immediate explicit reviewer decision")
        return self


class ScheduleRequest(Strict):
    interval_minutes: int = Field(ge=1, le=10080)
    enabled: bool = True
    first_run_at: AwareDatetime | None = None
