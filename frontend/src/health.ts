export type Health = { status: 'ok' | 'unavailable'; version: string };

export async function checkHealth(
  request: typeof fetch = fetch,
  signal?: AbortSignal,
): Promise<Health> {
  const response = await request('/api/health/ready', { signal, cache: 'no-store' });
  if (!response.ok && response.status !== 503) {
    throw new Error('Health endpoint unavailable');
  }
  const data: unknown = await response.json();
  if (
    typeof data !== 'object' || data === null ||
    !('status' in data) || !('version' in data) ||
    (data.status !== 'ok' && data.status !== 'unavailable') ||
    typeof data.version !== 'string' ||
    (response.ok !== (data.status === 'ok'))
  ) {
    throw new Error('Invalid health response');
  }
  return { status: data.status, version: data.version };
}
