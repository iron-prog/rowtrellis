import type { ReactNode } from 'react';
import { useId } from 'react';

const numberFormat = new Intl.NumberFormat();
export const fmt = (n: number | null | undefined) => n == null ? '—' : numberFormat.format(n);
export const date = (s: string | null | undefined) => s ? new Date(s).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : '—';
export const short = (s: string | null | undefined) => s ? s.slice(0, 8) : '—';
export const label = (s: string) => s.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
export function Badge({ value }: { value: string | null }) {
  const tone = value && ['accepted', 'approved', 'pass', 'ready', 'active', 'succeeded'].includes(value) ? 'good'
    : value && ['rejected', 'block', 'blocked', 'failed', 'error', 'removed', 'unavailable'].includes(value) ? 'bad'
    : value && ['review', 'warning', 'modified', 'preview', 'queued', 'running'].includes(value) ? 'warn' : 'neutral';
  return <span className={'badge ' + tone}><i />{value ? label(value) : 'Not available'}</span>;
}
export function Button({ children, onClick, kind = 'secondary', disabled, type = 'button' }: {
  children: ReactNode; onClick?: () => void; kind?: 'primary' | 'secondary' | 'danger' | 'ghost'; disabled?: boolean; type?: 'button' | 'submit';
}) {
  return <button type={type} className={'button ' + kind} disabled={disabled} onClick={onClick}>{children}</button>;
}
export function ErrorBox({ error, retry }: { error?: string | null; retry?: () => void }) {
  return error ? <div className="alert error" role="alert"><span>{error}</span>{retry && <Button onClick={retry}>Retry</Button>}</div> : null;
}
export function Notice({ children, tone = 'info' }: { children: ReactNode; tone?: 'info' | 'success' | 'warning' }) {
  return <div className={'alert ' + tone} role="status">{children}</div>;
}
export function Empty({ title, detail, action }: { title: string; detail?: string; action?: ReactNode }) {
  return <div className="empty"><span className="empty-mark" aria-hidden="true">◇</span><strong>{title}</strong>{detail && <p>{detail}</p>}{action}</div>;
}
export function Loading() { return <div className="loading" role="status"><span className="spinner" />Loading…</div>; }
export function Result<T>({ query, children }: {
  query: { data?: T; loading: boolean; error?: string; reload: () => void }; children: (data: T) => ReactNode;
}) {
  if (query.loading) return <Loading />;
  if (query.error) return <ErrorBox error={query.error} retry={query.reload} />;
  return query.data !== undefined ? <>{children(query.data)}</> : null;
}
export function Section({ title, subtitle, actions, children, className = '' }: {
  title?: string; subtitle?: string; actions?: ReactNode; children: ReactNode; className?: string;
}) {
  return <section className={'panel ' + className}>
    {(title || actions) && <div className="panel-head"><div>{title && <h2>{title}</h2>}{subtitle && <p>{subtitle}</p>}</div>{actions && <div className="actions">{actions}</div>}</div>}
    {children}
  </section>;
}
export function Heading({ title, description, children, crumb }: { title: string; description?: string; children?: ReactNode; crumb?: ReactNode }) {
  return <div className="page-heading"><div>{crumb && <div className="breadcrumb">{crumb}</div>}<h1>{title}</h1>{description && <p>{description}</p>}</div>{children && <div className="actions">{children}</div>}</div>;
}
export function Table({ headers, children, label: name }: { headers: string[]; children: ReactNode; label: string }) {
  return <div className="table-scroll" role="region" aria-label={name} tabIndex={0}><table aria-label={name}><thead><tr>{headers.map((h, i) => <th scope="col" key={i}>{h}</th>)}</tr></thead><tbody>{children}</tbody></table></div>;
}
export function Pager({ offset, count, more, previous, next }: { offset: number; count: number; more: boolean; previous: () => void; next: () => void }) {
  return <div className="pager"><span>{count ? `${fmt(offset + 1)}–${fmt(offset + count)}` : 'No items on this page'}</span><div className="actions">
    <Button disabled={offset === 0} onClick={previous}>Previous</Button>
    <Button disabled={!more} onClick={next}>Next</Button>
  </div></div>;
}
export function Metric({ title, value, detail, tone = '' }: { title: string; value: number | string; detail?: string; tone?: string }) {
  return <div className={'metric ' + tone}><span>{title}</span><strong>{typeof value === 'number' ? fmt(value) : value}</strong>{detail && <small>{detail}</small>}</div>;
}
export function Field({ label: text, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return <label className="field"><span>{text}</span>{children}{hint && <small>{hint}</small>}</label>;
}
export function Json({ value }: { value: unknown }) { return <pre className="json">{JSON.stringify(value, null, 2)}</pre>; }
export function Details({ label: text, children }: { label: string; children: ReactNode }) { return <details className="details"><summary>{text}</summary>{children}</details>; }
export function Bars({ values }: { values: { name: string; count: number; color: string }[] }) {
  const total = values.reduce((n, item) => n + item.count, 0);
  return <div className="bars">{values.map(v => <div className="bar-row" key={v.name}><span>{v.name}</span>
    <div className="bar-track"><div style={{ width: `${total ? v.count / total * 100 : 0}%`, background: v.color }} /></div><strong>{fmt(v.count)}</strong></div>)}</div>;
}
export function Confirm({ title, children, confirm, cancel, actionLabel, busy, danger }: {
  title: string; children: ReactNode; confirm: () => void; cancel: () => void; actionLabel: string; busy?: boolean; danger?: boolean;
}) {
  const id = useId();
  // Inline confirmation keeps focus order predictable; no fake modal.
  return <section className="confirm" aria-labelledby={id}><h3 id={id}>{title}</h3>{children}<div className="actions">
    <Button onClick={cancel} disabled={busy}>Cancel</Button><Button kind={danger ? 'danger' : 'primary'} disabled={busy} onClick={confirm}>{busy ? 'Working…' : actionLabel}</Button>
  </div></section>;
}
