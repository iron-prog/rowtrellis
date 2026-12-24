import { describe, expect, it, vi } from 'vitest';
import { checkHealth } from './health';

function mockResponse(status: number, data: unknown) {
  return vi.fn<typeof fetch>().mockResolvedValue(
    new Response(JSON.stringify(data), { status }),
  );
}

describe('checkHealth', () => {
  it('accepts the current ready response', async () => {
    const request = mockResponse(200, { status: 'ok', version: '0.10.1' });
    await expect(checkHealth(request)).resolves.toEqual({ status: 'ok', version: '0.10.1' });
    expect(request).toHaveBeenCalledWith('/api/health/ready', expect.any(Object));
  });
  it('reports database unavailable on 503', async () => {
    await expect(checkHealth(mockResponse(503, { status: 'unavailable', version: '0.10.1' })))
      .resolves.toMatchObject({ status: 'unavailable' });
  });
  it('rejects mismatched status', async () => {
    await expect(checkHealth(mockResponse(503, { status: 'ok', version: '0.1' }))).rejects.toThrow();
  });
  it('rejects unexpected response fields', async () => {
    await expect(checkHealth(mockResponse(200, { status: 'ok' }))).rejects.toThrow();
  });
  it('rejects server errors', async () => {
    await expect(checkHealth(mockResponse(500, {}))).rejects.toThrow();
  });
  it('propagates network failures', async () => {
    await expect(checkHealth(vi.fn<typeof fetch>().mockRejectedValue(new Error('offline'))))
      .rejects.toThrow('offline');
  });
});
