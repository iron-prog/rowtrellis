import { StrictMode, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { checkHealth, type Health } from './health';
import './style.css';

function App() {
  const [attempt, setAttempt] = useState(0);
  const [health, setHealth] = useState<Health | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 8000);
    let disposed = false;
    setLoading(true);
    setFailed(false);
    checkHealth(fetch, controller.signal).then(
      (result) => { if (!disposed) { setHealth(result); setLoading(false); } },
      () => { if (!disposed) { setFailed(true); setHealth(null); setLoading(false); } },
    );
    return () => { disposed = true; controller.abort(); window.clearTimeout(timeout); };
  }, [attempt]);

  const status = loading ? 'Checking services…' : failed ? 'API unreachable' :
    health?.status === 'ok' ? 'Ready' : 'Database or migration unavailable';
  return (
    <main>
      <header><strong>DataGuard</strong><span>System status</span></header>
      <section aria-labelledby="title">
        <h1 id="title">System readiness</h1>
        <div className="status" aria-live="polite" role="status">
          <span className={loading ? 'dot' : health?.status === 'ok' && !failed ? 'dot ready' : 'dot problem'} />
          <strong>{status}</strong>
        </div>
        {health && !loading && <p>Backend version: {health.version}</p>}
        <button type="button" disabled={loading} onClick={() => setAttempt((n) => n + 1)}>Check again</button>
      </section>
      <p className="note">CSV/XLSX ingestion, contract validation and historical comparison are available through the local CLI. Browser uploads and approvals are not available yet.</p>
    </main>
  );
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>);
