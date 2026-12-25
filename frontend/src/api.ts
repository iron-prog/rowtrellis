/** Same-origin API only. Credentials stay in memory and never enter URLs or storage. */
export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string, readonly row?: number | null) {
    super(message);
    this.name = 'ApiError';
  }
}
type Options = { method?: 'GET' | 'POST' | 'PUT' | 'DELETE'; body?: unknown; rawJson?: string; signal?: AbortSignal };
type ClientConfig = { token?: string; onUnauthorized?: () => void; request?: typeof fetch };
const messages: Record<number, string> = {
  401: 'Sign in with valid credentials.', 403: 'Your current role does not permit this action.',
  404: 'This resource is unavailable in your workspace.', 409: 'The data has changed or the action conflicts with existing data.',
  413: 'The request is too large.', 422: 'Check the supplied fields and try again.',
  429: 'Too many attempts. Wait before trying again.', 503: 'The service is temporarily unavailable.',
};
export class ApiClient {
  private readonly request: typeof fetch;
  constructor(private readonly config: ClientConfig = {}) { this.request = config.request ?? globalThis.fetch.bind(globalThis); }

  private async response(path: string, options: Options = {}): Promise<Response> {
    if (!path.startsWith('/') || path.startsWith('//') || /[\\#]/.test(path)) throw new Error('Invalid API path');
    const timeout = new AbortController();
    const id = setTimeout(() => timeout.abort(), 125_000);
    const signal = options.signal ? AbortSignal.any([options.signal, timeout.signal]) : timeout.signal;
    const headers = new Headers({ Accept: 'application/json' });
    if (this.config.token) headers.set('Authorization', 'Bearer ' + this.config.token);
    if (options.body !== undefined || options.rawJson !== undefined) headers.set('Content-Type', 'application/json');
    try {
      const result = await this.request('/api/v1' + path, {
        method: options.method ?? 'GET', headers, signal, cache: 'no-store',
        credentials: 'omit', redirect: 'error',
        body: options.rawJson ?? (options.body === undefined ? undefined : JSON.stringify(options.body)),
      });
      if (!result.ok) {
        if (result.status === 401 && this.config.token) this.config.onUnauthorized?.();
        // The server's structured domain errors contain safe messages, not cell values.
        const data: unknown = await result.json().catch(() => null);
        const err = typeof data === 'object' && data !== null ? data as Record<string, unknown> : {};
        const message = typeof err.message === 'string' ? err.message : messages[result.status] ?? 'The request could not be completed.';
        throw new ApiError(result.status, typeof err.error === 'string' ? err.error : 'request_failed',
          message, typeof err.source_row === 'number' ? err.source_row : null);
      }
      return result;
    } catch (error) {
      if (error instanceof ApiError || options.signal?.aborted) throw error;
      if (timeout.signal.aborted) throw new ApiError(0, 'timeout', 'Request timed out. Refresh the data before retrying a write.');
      throw new ApiError(0, 'network', 'Could not reach RowTrellis. Check the connection; refresh before retrying a write.');
    } finally { clearTimeout(id); }
  }
  async get<T>(path: string, signal?: AbortSignal): Promise<T> {
    return this.json<T>(path, { signal });
  }
  async json<T>(path: string, options: Options = {}): Promise<T> {
    const response = await this.response(path, options);
    if (response.status === 204) return undefined as T;
    try { return parseExactJson(await response.text()) as T; }
    catch { throw new ApiError(response.status, 'invalid_response', 'The server returned an unexpected response.'); }
  }
  async download(path: string, filename: string, signal: AbortSignal): Promise<void> {
    const response = await this.response(path, { signal });
    const blob = await response.blob();
    if (signal.aborted) return;
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename.replace(/[\\/]/g, '_');
    try { anchor.click(); }
    finally { setTimeout(() => URL.revokeObjectURL(url), 1000); }
  }
}
export const workspacePath = (id: string) => '/workspaces/' + encodeURIComponent(id);
export const paginated = (path: string, offset = 0, limit = 20) =>
  path + (path.includes('?') ? '&' : '?') + new URLSearchParams({ offset: String(offset), limit: String(limit) });
export const errorMessage = (error: unknown) => error instanceof ApiError
  ? error.message + (error.row != null ? ' (source row ' + error.row + ')' : '')
  : error instanceof Error ? error.message : 'Something went wrong.';

/** Keep signed 64-bit record integers exact in the UI. JSON strings (including
 * decimal strings) remain untouched; counts within JavaScript's safe range remain numbers. */
export function parseExactJson(text: string): unknown {
  return JSON.parse(text.replace(/"(?:\\[\s\S]|[^"\\])*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g, token => {
    if (token.startsWith('"') || !/^-?\d+$/.test(token)) return token;
    return Number.isSafeInteger(Number(token)) ? token : JSON.stringify(token);
  }));
}
