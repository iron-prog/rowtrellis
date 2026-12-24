import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiClient, errorMessage, paginated } from './api';
import type { Page } from './types';

type State<T> = { key: string; data?: T; error?: string; loading: boolean };
/** Immediately hide old results on a key change and abort stale work. */
export function useQuery<T>(api: ApiClient, path: string | null) {
  const [revision, setRevision] = useState(0);
  const key = (path ?? '') + ':' + revision;
  const [state, setState] = useState<State<T>>({ key: '', loading: true });
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    setState({ key, loading: true });
    api.get<T>(path, controller.signal).then(data => {
      if (!controller.signal.aborted) setState({ key, data, loading: false });
    }).catch(error => {
      if (!controller.signal.aborted) setState({ key, error: errorMessage(error), loading: false });
    });
    return () => controller.abort();
  }, [api, path, key]);
  const current = state.key === key ? state : { key, loading: !!path };
  return { ...current, reload: useCallback(() => setRevision(x => x + 1), []) };
}
export function usePage<T>(api: ApiClient, path: string, limit = 20) {
  const [offset, setOffset] = useState(0);
  const result = useQuery<Page<T>>(api, paginated(path, offset, limit));
  return { ...result, offset, limit, previous: () => setOffset(n => Math.max(0, n - limit)),
    next: () => { if (result.data?.next_offset != null) setOffset(result.data.next_offset); },
    first: () => { setOffset(0); result.reload(); } };
}
/** One mutation at a time, abort UI work on route or workspace teardown. */
export function useAction() {
  const active = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => () => { active.current?.abort(); active.current = null; }, []);
  const run = async <T,>(operation: (signal: AbortSignal) => Promise<T>, done?: (result: T) => void) => {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true); setError(null);
    try {
      const value = await operation(controller.signal);
      if (!controller.signal.aborted) done?.(value);
    } catch (err) {
      if (!controller.signal.aborted) setError(errorMessage(err));
    } finally {
      if (active.current === controller) {
        active.current = null;
        if (!controller.signal.aborted) setBusy(false);
      }
    }
  };
  return { busy, error, run, clear: () => setError(null), setError };
}
