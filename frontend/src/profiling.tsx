import { useMemo, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, Play, Search, Square, Upload } from 'lucide-react'
import { attach, get, isActive, send, sessionUrl, type Finding, type Metrics, type Page, type Process, type Session, type Status as SessionStatus } from './api'
import { date, last, mib, millis, number, percent, sampledPoints, title, useLive, windowPoints } from './telemetry'
import { Badge, DownloadLink, Empty, MetricStrip, Notice, Pagination, Panel, Status } from './ui'
import { ResourceCharts } from './overview'

export function Profiler({ target, selected, onSelect, live, metrics, theme }: {
  target?: { pid: number; thread?: { id: number; start_ticks: number } }; selected?: Session; onSelect: (id: string) => void
  live: ReturnType<typeof useLive>; metrics?: Metrics; theme: string
}) {
  const [pidText, setPidText] = useState(target?.pid.toString() ?? '')
  const [tids, setTids] = useState<number[]>([])
  const [name, setName] = useState('')
  const [workload, setWorkload] = useState('local-profile')
  const [duration, setDuration] = useState(30)
  const [interval, setInterval] = useState(250)
  const [file, setFile] = useState<File>()
  const client = useQueryClient()
  const pid = Number(pidText)
  const list = useQuery({ queryKey: ['processes','picker'], queryFn: ({ signal }) => get<Page<Process>>('/api/processes?limit=100', signal) })
  const threads = useQuery({ queryKey: ['threads', pid], enabled: pid > 0 && Number.isInteger(pid),
    queryFn: ({ signal }) => get<Page<Process>>(`/api/processes?pid=${pid}&limit=100`, signal) })
  const threadFromExplorer = target?.thread
  const [useExplorerThread,setUseExplorerThread] = useState(Boolean(threadFromExplorer))
  const confirmedThread = useExplorerThread && threadFromExplorer && threads.data?.items.find(t => t.id === threadFromExplorer.id && t.start_ticks === threadFromExplorer.start_ticks)
  const selectedTids = confirmedThread ? [confirmedThread.id] : tids
  const create = useMutation({ mutationFn: () => send<Session>('/api/sessions', {
    name: name.trim() || `PID ${pid}`, workload, duration_seconds: duration, interval_ms: interval, targets: [{ pid, tids: selectedTids }],
  }), onSuccess: session => {
    client.setQueryData(['session', session.id], session); void client.invalidateQueries({ queryKey: ['sessions'] }); onSelect(session.id)
  } })
  const stop = useMutation({ mutationFn: (id: string) => send<Session>(sessionUrl(id)+'/stop'),
    onSuccess: session => { client.setQueryData(['session', session.id], session); void client.invalidateQueries({ queryKey: ['sessions'] }) } })
  const upload = useMutation({ mutationFn: ({ id, capture }: { id: string; capture: File }) => attach(sessionUrl(id)+'/kernel', capture),
    onSuccess: session => { client.setQueryData(['session', session.id], session); void client.invalidateQueries({ queryKey: ['sessions'] }); setFile(undefined) } })
  const points = useMemo(() => isActive(selected) || !metrics
    ? sampledPoints(live.frames, live.meta?.ticks_per_second, live.meta?.started_ns) : windowPoints(metrics), [selected, live.frames, live.meta, metrics])
  const recent = last(points)
  const threadRows = useMemo(() => {
    const latest = new Map<string, typeof live.frames[number]>()
    for (const row of live.frames) {
      if (row.type === 'sample' && row.scope === 'thread')
        latest.set(`${row.pid}/${row.tid}/${row.task_start_ticks}`, row)
    }
    return [...latest.values()].slice(-20)
  }, [live.frames])
  const submit = (e: FormEvent) => { e.preventDefault(); create.mutate() }
  const canStart = !create.isPending && Number.isInteger(pid) && pid > 0 && selectedTids.length <= 64 && (!useExplorerThread || confirmedThread)
  return <>
    <MetricStrip label="Session measurements" items={[
      { label: 'Session', value: selected?.name ?? '—', detail: selected ? title(selected.status) : 'Choose a process to begin' },
      { label: 'Elapsed', value: recent ? `${number(Math.max(0, isActive(selected) ? recent.t : (selected?.ended ?? selected?.started ?? 0) - (selected?.started ?? 0)), 2)} s` : '—', detail: isActive(selected) ? 'Latest sample' : 'Recorded session' },
      { label: 'Sampling interval', value: selected ? `${selected.interval_ms} ms` : '—', detail: 'Procfs' },
      { label: 'CPU utilization', value: percent(recent?.cpu), detail: '% of one core' },
    ]}/>
    {selected && <ResourceCharts points={points} theme={theme} zoom/>}
    <div className="grid-profiler">
      <Panel title="Configure capture" aside={<button className="button primary" type="submit" form="profile-form" disabled={!canStart}><Play size={15}/>{create.isPending ? 'Starting…' : 'Start profiling'}</button>}>
        <form id="profile-form" onSubmit={submit} className="capture-form">
        <div className="form-grid">
          <label>Process PID<input id="profile-pid" type="number" list="known-processes" min="1" max="2147483647" required value={pidText} onChange={e => { setPidText(e.target.value); setTids([]); setUseExplorerThread(false) }}/></label>
          <datalist id="known-processes">{list.data?.items.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</datalist>
          <label>Session name<input value={name} placeholder="e.g. Lookup baseline" maxLength={120} onChange={e => setName(e.target.value)}/></label>
          <label>Duration (seconds)<input type="number" min="1" max="300" value={duration} required onChange={e => setDuration(Number(e.target.value))}/></label>
          <label>Sampling interval (ms)<input type="number" min="50" max="10000" value={interval} required onChange={e => setInterval(Number(e.target.value))}/></label>
          <label>Workload label<input required pattern="[ -~]+" maxLength={120} value={workload} onChange={e => setWorkload(e.target.value)}/></label>
          <label>Thread TIDs <small>Optional · all threads by default</small><select multiple aria-label="Thread TIDs" value={selectedTids.map(String)} onChange={e => { setUseExplorerThread(false); setTids([...e.target.selectedOptions].map(t => Number(t.value))) }}>
            {threads.data?.items.map(t => <option key={t.id} value={t.id}>{t.id} · {t.name}</option>)}</select></label>
        </div>
        {threads.error && <Notice error>{threads.error.message}</Notice>}
        {useExplorerThread && !confirmedThread && threads.isFetched && <Notice error>That thread generation is unavailable. Select a current thread or clear the selection. <button type="button" className="link" onClick={() => setUseExplorerThread(false)}>Clear requested thread</button></Notice>}
        {threads.data && threads.data.total > threads.data.items.length && <p className="muted">Showing the first 100 selectable threads. Omit TIDs to profile all.</p>}
        {create.error && <Notice error>{create.error.message}</Notice>}
      </form></Panel>
      <Panel title="Selected session" aside={selected && <Status value={selected.status}/>}>
        {!selected ? <Empty>Start a capture or select a session in Session History.</Empty> : <div className="capture-form">
          <div><h3>{selected.name}</h3><p className="muted mono">{selected.id}</p></div>
          <div className="inline-values"><span><b>{selected.targets.map(t => t.pid).join(', ')}</b><small>Selected PIDs</small></span><span><b>{millis(recent?.wait == null ? null : recent.wait * 1e6)}</b><small>Runnable wait</small></span><span><b>{number(recent?.switches, 0)}</b><small>Context switches</small></span></div>
          <Badge tone={isActive(selected) ? 'green' : ''}>{isActive(selected) ? live.state + ' · procfs' : selected.reason ? title(selected.reason) : 'Capture ended'}</Badge>
          {isActive(selected) ? <button className="button danger" disabled={stop.isPending || selected.status === 'stopping'} onClick={() => stop.mutate(selected.id)}><Square size={14}/> Stop profiling</button>
            : <div className="action-row"><DownloadLink href={sessionUrl(selected.id)+'/captures/procfs.ndjson'}>Procfs capture</DownloadLink>
              <DownloadLink href={sessionUrl(selected.id)+'/reports/diagnose?download=true'}>Diagnosis JSON</DownloadLink></div>}
          {stop.error && <Notice error>{stop.error.message}</Notice>}
          {!isActive(selected) && !selected.kernel_capture_attached && <div className="upload"><label>Import completed eBPF capture<input type="file" accept=".ndjson,.jsonl" onChange={e => setFile(e.target.files?.[0])}/></label>
            <button className="button" disabled={!file || upload.isPending} onClick={() => file && upload.mutate({ id: selected.id, capture: file })}><Upload size={14}/> Import capture</button></div>}
          {selected.kernel_capture_attached && <DownloadLink href={sessionUrl(selected.id)+'/captures/kernel.ndjson'}>Imported eBPF capture</DownloadLink>}
          {upload.error && <Notice error>{upload.error.message}</Notice>}
        </div>}
      </Panel>
    </div>
    <Panel title="Observed threads" aside={<Badge>{isActive(selected) ? 'Latest procfs samples' : 'Completed capture'}</Badge>}>
      {isActive(selected) && threadRows.length ? <div className="table-wrapper"><table><thead><tr><th>TID</th><th>PID</th><th>Command</th><th>State</th><th>Cumulative CPU ticks</th><th>Voluntary / involuntary switches</th></tr></thead>
        <tbody>{threadRows.map(t => <tr key={`${t.pid}/${t.tid}/${t.task_start_ticks}`}><td className="numeric">{t.tid}</td><td className="numeric">{t.pid}</td><td>{t.comm ?? '—'}</td><td>{t.state ?? '—'}</td><td className="numeric">{number(t.cpu_ticks,0)}</td><td className="numeric">{number(t.voluntary_switches,0)} / {number(t.involuntary_switches,0)}</td></tr>)}</tbody></table></div>
        : !isActive(selected) && metrics?.windows.at(-1)?.entities.some(e => e.tid != null) ? <div className="table-wrapper"><table><thead><tr><th>TID</th><th>PID</th><th>Generation</th><th>CPU ticks in final window</th><th>Runnable wait</th></tr></thead>
          <tbody>{metrics.windows.at(-1)!.entities.filter(e => e.tid != null).slice(0,20).map(t => <tr key={`${t.tgid}/${t.tid}/${t.task_start_ticks ?? t.task_start_ns}`}><td className="numeric">{t.tid}</td><td className="numeric">{t.tgid}</td><td className="numeric">{t.task_start_ticks ?? t.task_start_ns ?? '—'}</td><td className="numeric">{number(t.procfs?.counters.cpu_ticks?.delta,0)}</td><td className="numeric">{millis(t.scheduler?.runnable_wait?.total_ns ?? t.procfs?.counters.runnable_wait_ns?.delta)}</td></tr>)}</tbody></table></div>
          : <Empty>{selected ? 'Thread observations are unavailable.' : 'Start a capture to see its thread observations.'}</Empty>}
      <div className="panel-note">Up to 20 observed thread generations. Sampled call stacks are unavailable.</div>
    </Panel>
  </>
}

export function Explorer({ metrics, findings, inspect }: { metrics?: Metrics; findings: Finding[]; inspect: (pid: number, thread?: Process) => void }) {
  const [q,setQ] = useState('')
  const [offset,setOffset] = useState(0)
  const [pid,setPid] = useState<number>()
  const [sort,setSort] = useState('id')
  const [picked,setPicked] = useState('')
  const size = 100
  const query = useQuery({ queryKey: ['processes', q, pid], queryFn: ({ signal }) => get<Page<Process>>(
    `/api/processes?limit=${size}&q=${encodeURIComponent(q)}${pid ? `&pid=${pid}` : ''}`, signal) })
  const next = useQuery({ queryKey: ['processes', q, pid, offset], enabled: offset > 0, queryFn: ({ signal }) => get<Page<Process>>(
    `/api/processes?limit=${size}&offset=${offset}&q=${encodeURIComponent(q)}${pid ? `&pid=${pid}` : ''}`, signal) })
  const data = offset ? next.data : query.data
  const window = last(metrics?.windows ?? [])
  const rows = (data?.items ?? []).map(p => {
    const entity = window?.entities.find(e => pid ? e.tgid === pid && e.tid === p.id && e.task_start_ticks === p.start_ticks
      : e.tgid === p.id && e.tid == null && e.process_start_ticks === p.start_ticks)
    const points = metrics && entity && !pid ? windowPoints({ ...metrics, windows: window ? [window] : [] }, p.id) : []
    const ticks = entity?.procfs?.counters.cpu_ticks, hz = metrics?.metadata.inputs.find(i => i.source === 'procfs')?.ticks_per_second
    return { ...p, entity, cpu: ticks?.covered_ns && hz ? ticks.delta/hz/ticks.covered_ns*1e11 : last(points)?.cpu }
  }).sort((a,b) => sort === 'name' ? a.name.localeCompare(b.name) : sort === 'cpu' ? (b.cpu ?? -1)-(a.cpu ?? -1) : a.id-b.id)
  const selection = rows.find(p => `${p.id}/${p.start_ticks}` === picked)
  const showThreads = (id: number) => { setPid(id); setPicked(''); setOffset(0); setQ('') }
  return <div className="stitch-columns">
    <Panel title={pid ? `Threads of PID ${pid}` : 'Process & thread hierarchy'} aside={pid && <button className="button" onClick={() => { setPid(undefined); setPicked(''); setOffset(0) }}>All processes</button>}>
    <div className="toolbar"><label className="search"><Search size={16}/><input aria-label="Search processes" placeholder="Search by process name" value={q} onChange={e => { setQ(e.target.value); setOffset(0) }}/></label>
      <label className="inline-control">Sort page<select value={sort} onChange={e => setSort(e.target.value)}><option value="id">PID / TID</option><option value="name">Name</option><option value="cpu">CPU utilization</option></select></label></div>
    {(query.error || next.error) && <Notice error>{(query.error || next.error)?.message}</Notice>}
    {!rows.length ? <Empty>{query.isFetching || next.isFetching ? 'Loading processes…' : 'No matching processes.'}</Empty> : <div className="table-wrapper"><table>
      <thead><tr><th>Command / thread</th><th>{pid ? 'TID' : 'PID'}</th><th>State</th><th>CPU</th><th>Peak RSS</th><th>Runnable wait</th><th>Actions</th></tr></thead>
      <tbody>{rows.map(p => {
        const counters = p.entity?.procfs?.counters
        return <tr key={p.id} className={p === selection ? "selected-row" : undefined}><td><button className="link" aria-pressed={p === selection} onClick={() => setPicked(`${p.id}/${p.start_ticks}`)}>{p.name || "Unnamed task"}</button></td><td className="numeric">{p.id}</td><td>{p.state}</td><td>{percent(p.cpu)}</td><td>{mib(p.entity?.procfs?.peak_sampled_rss_bytes)}</td>
          <td className="numeric">{millis(p.entity?.scheduler?.runnable_wait?.total_ns ?? counters?.runnable_wait_ns?.delta)}</td>
          <td><div className="action-row">{!pid && <button className="link" onClick={() => showThreads(p.id)}>Threads</button>}<button className="link" onClick={() => inspect(pid ?? p.id, pid ? p : undefined)}>Profile <ArrowUpRight size={12}/></button></div></td></tr>
      })}</tbody></table></div>}
    {data && <Pagination offset={offset} limit={size} total={data.total} set={setOffset}/>}
    <div className="panel-note">Measurements require a matching process or thread generation in the selected capture. Open Threads for the available TIDs.</div>
    </Panel>
    <Panel title="Process inspector" aside={selection && <Badge>{pid ? 'TID' : 'PID'} {selection.id}</Badge>}>
      {selection ? <><dl className="details inspector">
        <div><dt>Command</dt><dd>{selection.name || '—'}</dd></div>
        <div><dt>Observed state</dt><dd>{selection.state}</dd></div>
        <div><dt>Start ticks</dt><dd>{number(selection.start_ticks,0)}</dd></div>
        <div><dt>CPU utilization</dt><dd>{percent(selection.cpu)}</dd></div>
        <div><dt>Sampled peak RSS</dt><dd>{mib(selection.entity?.procfs?.peak_sampled_rss_bytes)}</dd></div>
        <div><dt>Runnable wait</dt><dd>{millis(selection.entity?.scheduler?.runnable_wait?.total_ns ?? selection.entity?.procfs?.counters.runnable_wait_ns?.delta)}</dd></div>
        <div><dt>Threads observed</dt><dd>{selection.entity && !pid ? number(new Set(window?.entities.filter(e => e.tgid === selection.id && e.tid != null).map(e => e.tid)).size,0) : '—'}</dd></div>
        <div><dt>Voluntary / involuntary switches</dt><dd>{number(selection.entity?.procfs?.counters.voluntary_switches?.delta,0)} / {number(selection.entity?.procfs?.counters.involuntary_switches?.delta,0)}</dd></div>
        <div><dt>Read / write accounting</dt><dd>{number(selection.entity?.procfs?.counters.read_bytes?.delta,0)} / {number(selection.entity?.procfs?.counters.write_bytes?.delta,0)} B</dd></div>
        <div><dt>Findings in window</dt><dd>{selection.entity ? findings.filter(f => f.process.tgid === selection.entity?.tgid && f.window.index === window?.index).length : '—'}</dd></div>
      </dl><div className="toolbar">
        {!pid && <button className="button" onClick={() => showThreads(selection.id)}>Inspect threads</button>}
        <button className="button primary" onClick={() => inspect(pid ?? selection.id, pid ? selection : undefined)}>{pid ? 'Profile thread' : 'Profile process'}</button>
      </div></> : <Empty>{picked ? 'The selected process is outside this page or no longer available.' : 'Select a command to inspect its identity and matching telemetry.'}</Empty>}
    </Panel>
  </div>
}

export function History({ selected, onSelect, open, baseline, selectBaseline }: { selected?: Session; onSelect: (id: string) => void; open: (id: string) => void; baseline: string; selectBaseline: (id: string) => void }) {
  const [q,setQ] = useState('')
  const [status,setStatus] = useState<SessionStatus | ''>('')
  const [offset,setOffset] = useState(0)
  const limit = 15
  const data = useQuery({ queryKey: ['history', q, status, offset], queryFn: ({ signal }) =>
    get<Page<Session>>(`/api/sessions?limit=${limit}&offset=${offset}&q=${encodeURIComponent(q)}${status ? `&status=${status}` : ''}`, signal), refetchInterval: 4000 })
  return <>
  <Panel title="Profiling capture archive" aside={<span className="mono muted">{number(data.data?.total,0)} sessions</span>}>
    <div className="toolbar"><label className="search"><Search size={16}/><input placeholder="Search name, workload or ID" aria-label="Search sessions" value={q} onChange={e => { setQ(e.target.value); setOffset(0) }}/></label>
      <label className="inline-control">Status<select value={status} onChange={e => { setStatus(e.target.value as SessionStatus | ''); setOffset(0) }}>
        <option value="">All statuses</option>{['running','stopping','completed','stopped','failed','interrupted'].map(s => <option key={s}>{s}</option>)}</select></label></div>
    {data.error && <Notice error>{data.error.message}</Notice>}
    {data.data?.items.length ? <div className="table-wrapper"><table><thead><tr><th>Session</th><th>Workload</th><th>Status</th><th>Started</th><th>Duration</th><th>Telemetry</th><th>Actions</th></tr></thead>
      <tbody>{data.data.items.map(s => <tr key={s.id} className={selected?.id === s.id ? "selected-row" : undefined}><td><button className="link" aria-pressed={selected?.id === s.id} onClick={() => onSelect(s.id)}>{s.name}</button></td><td>{s.workload}</td><td><Status value={s.status}/></td><td>{date(s.started)}</td><td className="numeric">{s.ended == null ? '—' : `${number(s.ended-s.started,2)} s`}</td>
        <td>{s.kernel_capture_attached ? 'Procfs + saved eBPF' : 'Procfs'}</td>
        <td><div className="action-row"><button className="button" onClick={() => open(s.id)}>Reopen</button>{!isActive(s) && <><button className="button" onClick={() => selectBaseline(s.id)}>{baseline === s.id ? 'Selected baseline' : 'Use as baseline'}</button>
          <DownloadLink href={sessionUrl(s.id)+'/reports/report?download=true'}>Report</DownloadLink></>}</div></td></tr>)}</tbody></table></div>
      : <Empty>{data.isFetching ? 'Loading history…' : 'No sessions match these filters.'}</Empty>}
    {data.data && <Pagination offset={offset} limit={limit} total={data.data.total} set={setOffset}/>}
  </Panel>
  <Panel title={selected ? `Selected capture · ${selected.name}` : 'Selected capture manifest'} aside={selected && <Status value={selected.status}/>}>
    {selected ? <><MetricStrip label="Capture metadata" items={[
      { label:'Session ID', value:selected.id }, { label:'Workload', value:selected.workload },
      { label:'Sampling interval', value:`${selected.interval_ms} ms` }, { label:'Selected processes', value:selected.targets.map(t => t.pid).join(', ') },
    ]}/><div className="toolbar">
      <button className="button primary" onClick={() => open(selected.id)}>Open profiler</button>
      {!isActive(selected) && <><DownloadLink href={sessionUrl(selected.id)+'/captures/procfs.ndjson'}>Procfs capture</DownloadLink>
        {selected.kernel_capture_attached && <DownloadLink href={sessionUrl(selected.id)+'/captures/kernel.ndjson'}>Kernel capture</DownloadLink>}
        <DownloadLink href={sessionUrl(selected.id)+'/reports/report?download=true'}>Download report</DownloadLink></>}
    </div></> : <Empty>Select a recorded session to inspect its metadata and downloads.</Empty>}
  </Panel>
  </>
}
