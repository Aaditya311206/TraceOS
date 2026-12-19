import type { ReactNode } from 'react'
import { Activity, AlertCircle, ChevronLeft, ChevronRight, CircleDashed, Download } from 'lucide-react'
import { title } from './telemetry'

export function Badge({ children, tone = '' }: { children: ReactNode; tone?: string }) {
  return <span className={`badge ${tone}`}><i />{children}</span>
}
export function statusTone(s: string) {
  return ['running', 'completed', 'corroborated', 'measured_pattern', 'measured', 'no_reported_loss'].includes(s) ? 'green'
    : ['failed', 'regressed'].includes(s) ? 'red' : ['tentative', 'degraded', 'interrupted', 'stopping', 'inconclusive'].includes(s) ? 'amber' : ''
}
export function Status({ value }: { value: string }) { return <Badge tone={statusTone(value)}>{title(value)}</Badge> }
export function Panel({ title: heading, aside, children, className = '' }: { title: ReactNode; aside?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={`panel ${className}`}><div className="panel-head"><h2>{heading}</h2>{aside}</div>{children}</section>
}
export function Empty({ children }: { children: ReactNode }) { return <div className="empty"><CircleDashed size={18}/><div>{children}</div></div> }
export function Notice({ children, error = false }: { children: ReactNode; error?: boolean }) {
  return <div className={`notice ${error ? 'error' : ''}`} role={error ? 'alert' : 'status'}>{error ? <AlertCircle size={16}/> : <Activity size={16}/>}<div>{children}</div></div>
}
export function DownloadLink({ href, children }: { href: string; children: ReactNode }) {
  return <a className="button" href={href} download><Download size={14}/>{children}</a>
}
export function Pagination({ offset, limit, total, set }: { offset: number; limit: number; total: number; set: (offset: number) => void }) {
  return <div className="pagination"><span>{total ? `${offset+1}–${Math.min(total, offset+limit)} of ${total}` : '0 results'}</span>
    <button aria-label="Previous page" disabled={offset === 0} onClick={() => set(Math.max(0, offset-limit))}><ChevronLeft size={16}/></button>
    <button aria-label="Next page" disabled={offset+limit >= total} onClick={() => set(offset+limit)}><ChevronRight size={16}/></button></div>
}

export function MetricStrip({ items, label }: { items: { label: string; value: ReactNode; detail?: ReactNode }[]; label: string }) {
  return <section className="metric-strip" aria-label={label}>
    {items.map(item => <div key={item.label}><span>{item.label}</span><strong>{item.value}</strong>{item.detail && <small>{item.detail}</small>}</div>)}
  </section>
}
