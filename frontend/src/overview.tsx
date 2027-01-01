import { useMemo } from 'react'
import { ArrowRight, Cpu, Database, MemoryStick } from 'lucide-react'
import type { Diagnosis, Finding, Metrics, Session } from './api'
import { Chart, lineOptions } from './charts'
import { Badge, Empty, MetricStrip, Panel, Status } from './ui'
import { date, latest, mib, number, percent, sampledPoints, title, windowPoints, useLive, type Point, millis, processWindows } from './telemetry'

export function ResourceCharts({ points, theme, zoom = false, wide = false, series = "both" }: { points: Point[]; theme: string; zoom?: boolean; wide?: boolean; series?: "both" | "cpu" | "rss" }) {
  const cpu = useMemo(() => lineOptions([{ name: 'CPU utilization', data: points.map(x => [x.t, x.cpu]) }], '%', zoom), [points, theme, zoom])
  const rss = useMemo(() => lineOptions([{ name: 'Resident memory', data: points.map(x => [x.t, x.rss == null ? null : x.rss/1048576]), color: '#4d70b8' }], ' MiB', zoom), [points, theme, zoom])
  return <div className={wide ? "stitch-stack" : "grid-two charts-grid"}>
    {series !== "rss" && <Panel className="chart-panel" title={<><Cpu size={16}/> CPU utilization</>} aside={<span className="legend"><i/> % of one core</span>}>
      {points.some(p => p.cpu != null) ? <Chart label="CPU utilization chart" option={cpu} height={211}/> : <Empty>Waiting for comparable CPU samples.</Empty>}
    </Panel>}
    {series !== "cpu" && <Panel className="chart-panel" title={<><MemoryStick size={16}/> Resident memory</>} aside={<span className="legend blue"><i/> RSS · MiB</span>}>
      {points.some(p => p.rss != null) ? <Chart label="Resident memory chart" option={rss} height={211}/> : <Empty>Memory samples are unavailable.</Empty>}
    </Panel>}
  </div>
}

export function Overview({ metrics, live, active, sessions, findings, diagnoses, scope, setScope, theme, open, go, openDiagnosis }: {
  metrics?: Metrics; live: ReturnType<typeof useLive>; active: boolean; sessions: Session[]
  findings: Finding[]; diagnoses: Diagnosis[]; scope: string; setScope: (s: string) => void
  openDiagnosis: (finding?: Finding) => void
  theme: string; open: (id: string) => void; go: (page: 'findings' | 'diagnosis' | 'history' | 'live') => void
}) {
  const points = useMemo(() => {
    if (active) return sampledPoints(live.frames, live.meta?.ticks_per_second, live.meta?.started_ns)
    if (!metrics) return []
    return windowPoints(scope === 'all' ? metrics : { ...metrics, windows: metrics.windows.filter(w => String(w.index) === scope) })
  }, [active, live.frames, live.meta, metrics, scope])
  const wait = latest(points, 'wait')
  const selectedWindows = (metrics?.windows ?? []).filter(w => scope === 'all' || String(w.index) === scope)
  const ids = new Set(selectedWindows.flatMap(w => w.entities.map(e => e.tgid)))
  const tids = new Set(selectedWindows.flatMap(w => w.entities.filter(e => e.tid != null).map(e => `${e.tgid}:${e.tid}:${e.task_start_ticks ?? e.task_start_ns}`)))
  if (active) for (const row of live.frames) {
    if (row.pid != null && row.type === 'sample') ids.add(row.pid)
    if (row.tid && row.type === 'sample') tids.add(`${row.pid}:${row.tid}:${row.task_start_ticks}`)
  }
  const families = metrics?.quality.inputs.find(s => s.source === 'ebpf')?.families
  const measured = processWindows(selectedWindows)
  const top = diagnoses.flatMap(row => row.ranked_causes.filter(c => c.rank_key[0] > 0).map(c => ({ ...c, row })))
    .filter(x => scope === 'all' || String(x.row.window.index) === scope)
    .sort((a,b) => b.rank_key[0]-a.rank_key[0] || b.rank_key[2]-a.rank_key[2])[0]
  const latestFindings = findings.filter(f => scope === 'all' || String(f.window.index) === scope).sort((a,b) => b.window.index-a.window.index)
  const relevant = latestFindings.filter((f,i) => latestFindings.findIndex(row => row.category === f.category) === i).slice(0,4)
  return <>
    <MetricStrip label="Selected telemetry summary" items={[
      { label: 'CPU utilization', value: percent(latest(points, 'cpu')), detail: 'Latest observed · one-core basis' },
      { label: 'Resident memory', value: mib(latest(points, 'rss')), detail: active ? 'Latest sampled RSS' : 'Selected window · sampled peak' },
      { label: 'Runnable wait', value: millis(wait == null ? null : wait * 1e6), detail: 'Latest observed interval' },
      { label: 'Monitored targets', value: metrics || live.frames.length ? `${ids.size} / ${tids.size}` : '—', detail: 'Processes / thread generations' },
    ]}/>
    <div className="section-label"><div><h2>Resource activity</h2><span>Seconds from capture start</span></div>
      <label className="inline-control">Observation window <select aria-label="Observation window" value={scope} onChange={e => setScope(e.target.value)} disabled={!metrics}>
        <option value="all">Entire capture</option>{metrics?.windows.map(w => <option key={w.index} value={w.index}>{number(w.start_ns / 1e9)}–{number(w.end_ns_exclusive / 1e9)} s</option>)}
      </select></label>
    </div>
    <div className="stitch-columns">
    <div className="stitch-stack">
    <ResourceCharts points={points} theme={theme} wide series="cpu"/>

      <Panel title={<><Database size={16}/> Telemetry completeness</>} aside={<Badge tone={families ? 'green' : ''}>{families ? 'Saved eBPF' : metrics || active ? 'Procfs only' : 'No capture selected'}</Badge>}>
        <div className="table-wrapper"><table><thead><tr><th>Family</th><th>Accepted events</th><th>Ring drops</th><th>Coverage</th></tr></thead><tbody>
          {['scheduler','syscalls','block','tcp'].map(f => <tr key={f}><td>{title(f === 'tcp' ? 'TCP' : f)}</td><td className="numeric">{number(families?.[f]?.accepted, 0)}</td>
            <td className="numeric">{number(families?.[f]?.loss?.ring_drops, 0)}</td><td><Status value={families?.[f]?.coverage ?? families?.[f]?.state ?? 'unavailable'}/></td></tr>)}
        </tbody></table></div>
        {metrics && <div className="panel-note">{metrics.quality.inputs.map(i => `${i.source}: ${title(i.status)}`).join(' · ')}
          {metrics.quality.source_overlap_ns != null && ` · overlap ${millis(metrics.quality.source_overlap_ns)}`}</div>}
      </Panel>
    <ResourceCharts points={points} theme={theme} wide series="rss"/>
    {families && selectedWindows.length > 0 && <Panel title="Kernel measurements" aside={<Badge>Per-process · selected window</Badge>}>
      <div className="table-wrapper"><table><thead><tr><th>PID</th><th>Window</th><th>Runnable p95</th><th>Syscall p95</th><th>Request service p95</th><th>Original-bio p95</th><th>TCP SRTT p95</th></tr></thead>
        <tbody>{selectedWindows.slice(-8).flatMap(w => w.entities.filter(e => e.tid == null).map(e => <tr key={`${w.index}:${e.tgid}:${e.process_start_ticks}`}>
          <td className="numeric">{e.tgid}</td><td>{w.index}</td><td>{millis(e.scheduler?.runnable_wait?.p95.estimate_ns)}</td>
          <td>{millis(e.syscalls?.latency.p95.estimate_ns)}</td><td>{millis(e.block?.service_latency?.p95.estimate_ns)}</td>
          <td>{millis(e.original_bio?.submit_to_completion_latency.p95.estimate_ns)}</td><td>{millis(e.tcp?.srtt?.p95.estimate_ns)}</td></tr>))}</tbody></table></div>
      <div className="panel-note">Up to eight recent selected windows. Percentile estimates are aggregate histogram midpoints.</div>
    </Panel>}
    </div>
    <div className="stitch-stack">
      <Panel title="Automated findings" aside={<button className="link" onClick={() => openDiagnosis()}>Explore causes <ArrowRight size={14}/></button>}>
        {top ? <div className="evidence-summary"><Badge tone="green">Supported explanation</Badge><h3>{title(top.cause)}</h3><span className="muted">PID {top.row.process.tgid} · window {top.row.window.index}</span></div>
          : <div className="panel-note">No supported cause in this selection.</div>}
        {relevant.length ? <div className="evidence-list">{relevant.map((f,i) => <div className="evidence-row" key={i}><button className="link" onClick={() => openDiagnosis(f)}>{title(f.category)} <ArrowRight size={13}/></button><div className="subline">PID {f.process.tgid} · window {f.window.index} · {title(f.evidence_quality.grade)}</div></div>)}</div> : <div className="panel-note">No threshold findings in this selection.</div>}
        {measured.some(e => e.block?.service_latency || e.original_bio) && <div className="panel-note">Request service and original-bio latency are available in the event evidence.</div>}
        <div className="panel-note"><button className="link" onClick={() => go('findings')}>Open bottleneck analysis <ArrowRight size={14}/></button></div>
      </Panel>
    <Panel title="Recent captures" aside={<button className="link" onClick={() => go('history')}>Session history <ArrowRight size={14}/></button>}>
      {sessions.length ? <ul className="compact-list capture-list">{sessions.slice(0,5).map(s => <li key={s.id}><div><button className="link" onClick={() => open(s.id)}>{s.name}</button><small className="subline mono">{date(s.started)} · {s.kernel_capture_attached ? 'Imported eBPF' : 'Procfs'}</small></div><Status value={s.status}/></li>)}</ul>
        : <div className="panel-note">No local profiling sessions yet. <button className="link" onClick={() => go('live')}>Start a session <ArrowRight size={14}/></button></div>}
    </Panel>
    <Panel title="Local activity"><div className="panel-note"><strong className="mono">{sessions.filter(s => s.status === 'running' || s.status === 'stopping').length}</strong> active profiling sessions</div></Panel>
    </div>
    </div>
  </>
}
