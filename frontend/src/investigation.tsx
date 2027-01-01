import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, ScanLine, Waypoints } from 'lucide-react'
import type { Diagnosis, Finding, Frame, Metrics, Node } from './api'
import { Chart, palette, type ChartOption } from './charts'
import { kernelSlice, millis, NS, number, title } from './telemetry'
import { Badge, DownloadLink, Empty, Notice, Pagination, Panel, Status } from './ui'

export interface Focus { start: number; end: number; tid?: number }
const lanes = ['On CPU', 'Runnable wait', 'Syscall', 'Synchronization', 'Request I/O', 'Original bio', 'TCP', 'Other']
const colors = ['#6e747a','#3962a3','#8262a5','#b84314','#367362','#5b8092','#826832','#777774']
const intervalEvents = new Set(['on_cpu','runnable','syscall','block_complete','original_bio_complete'])
function lane(row: Frame) {
  if (row.event === 'on_cpu') return 0
  if (row.event === 'runnable') return 1
  if (row.family === 'syscalls') return row.category === 'futex' ? 3 : 2
  if (row.event === 'original_bio_complete') return 5
  if (row.family === 'block') return 4
  if (row.family === 'tcp') return 6
  return 7
}
const threadKey = (row: Frame) => row.tid == null ? 'unknown' : `${row.tgid ?? 'unknown'}/${row.tid}/${row.task_start_ns ?? 'unknown'}`

export function interval(row: Frame, origin: number) {
  const end = ((row.ts_ns ?? origin) - origin) / NS
  return [intervalEvents.has(row.event ?? '') && row.duration_ns != null ? end - row.duration_ns/NS : end, end] as const
}

export function Timeline({ path, focus, theme }: { path?: string; focus?: Focus; theme: string }) {
  const [family,setFamily] = useState('all')
  const [group,setGroup] = useState<'event'|'thread'>('event')
  const [tid,setTid] = useState(focus?.tid?.toString() ?? '')
  const [from,setFrom] = useState('')
  const [to,setTo] = useState('')
  const [range,setRange] = useState<{ from: number | null; to: number | null; tid: number | null }>({ from: null, to: null, tid: focus?.tid ?? null })
  const [offset,setOffset] = useState(0)
  const [picked,setPicked] = useState<Frame>()
  const query = useQuery({ queryKey: ['event-slice', path, range, family], enabled: !!path,
    queryFn: ({ signal }) => kernelSlice(path!, range.from, range.to, family, range.tid, signal), staleTime: 60_000, gcTime: 30_000 })
  const d = query.data
  const initialZoom = d && focus && range.from == null && range.to == null ? { startValue: Math.max(0, (focus.start-d.start)/NS), endValue: Math.max(0, (focus.end-d.start)/NS) } : {}
  const option: ChartOption = useMemo(() => {
    const c = palette()
    const threadKeys = group === 'thread' ? [...new Set(d?.events.map(threadKey) ?? [])] : []
    const visibleThreads = threadKeys.slice(0,12)
    const threadLanes = visibleThreads.map(key => key === 'unknown' ? 'TID unavailable' : `TID ${key.split('/')[1]}${threadKeys.filter(k => k.split('/')[1] === key.split('/')[1]).length > 1 ? ` · ${visibleThreads.indexOf(key)+1}` : ''}`)
    if (threadKeys.length > visibleThreads.length) threadLanes.push('Other threads')
    const indexes = new Map(visibleThreads.map((key,index) => [key,index]))
    return { animation: false, grid: { top: 18, left: 112, right: 18, bottom: 56 },
      xAxis: { type: 'value', min: range.from ?? 0, max: range.to ?? (d ? (d.end-d.start)/NS : undefined),
        axisLabel: { color: c.text, formatter: (value: number) => `${number(value,3)}s`, hideOverlap: true }, splitLine: { lineStyle: { color: c.line, type: 'dashed' } } },
      yAxis: { type: 'category', data: group === 'thread' ? threadLanes : lanes, axisLabel: { color: c.text, fontSize: 10 }, splitLine: { show: true, lineStyle: { color: c.line } } },
      dataZoom: [{ type: 'inside', filterMode: 'weakFilter', ...initialZoom }, { type: 'slider', height: 20, bottom: 10, filterMode: 'weakFilter', ...initialZoom, textStyle: { color: c.text }, borderColor: c.line }],
      tooltip: { trigger: 'item', renderMode: 'richText', formatter: param => {
        const index = Array.isArray(param) ? param[0].dataIndex : param.dataIndex
        const row = d?.events[index]
        if (!row || !d) return ''
        const [start,end] = interval(row,d.start)
        return `${title(row.event ?? '')} · PID ${row.tgid ?? '—'} · TID ${row.tid ?? '—'}\n${number(start,6)}–${number(end,6)} s`
      } },
      series: [{ type: 'custom', encode: { x: [0, 1], y: 2 }, data: d?.events.map(row => [...interval(row,d.start), group === 'thread' ? indexes.get(threadKey(row)) ?? visibleThreads.length : lane(row), lane(row)]) ?? [],
        renderItem(params, api) {
          const a = api.coord([api.value(0), api.value(2)]), b = api.coord([api.value(1), api.value(2)])
          const bounds = params.coordSys as unknown as { x: number; width: number }
          const x = Math.max(bounds.x, a[0]), far = Math.min(bounds.x+bounds.width, b[0])
          if (far < x) return
          return { type: 'rect', shape: { x, y: a[1]-6, width: Math.max(2, far-x), height: 12 },
            style: { fill: colors[Number(api.value(3))], opacity: .76 } }
        } }]
    }
  // The chart uses the selected evidence window from the current navigation.
  }, [d, theme, range, focus, group])
  if (!path) return <Panel title="Kernel timeline"><Empty>Choose a historical kernel trial or attach an aligned eBPF capture to a completed session. Procfs samples provide no precise execution intervals.</Empty></Panel>
  return <>
    <Panel title="Synchronized kernel & thread swimlanes" aside={<Badge>Completed eBPF capture</Badge>}>
      <form className="toolbar timeline-tools" onSubmit={event => {
        event.preventDefault(); setOffset(0); setPicked(undefined)
        setRange({ from: from === '' ? null : Number(from), to: to === '' ? null : Number(to), tid: tid === '' ? null : Number(tid) })
      }}>
        <label>Family<select value={family} onChange={e => { setFamily(e.target.value); setOffset(0); setPicked(undefined) }}>
          <option value="all">All families</option>{['scheduler','syscalls','block','tcp'].map(f => <option key={f}>{f}</option>)}</select></label>
        <label>Group lanes<select value={group} onChange={e => setGroup(e.target.value as typeof group)}><option value="event">Event type</option><option value="thread">Thread generation</option></select></label>
        <label>Thread ID<input type="number" min="1" value={tid} onChange={e => setTid(e.target.value)} placeholder="All"/></label>
        <label>From (s)<input type="number" min="0" step="any" value={from} onChange={e => setFrom(e.target.value)} placeholder="Start"/></label>
        <label>To (s)<input type="number" min={from || '0'} step="any" value={to} onChange={e => setTo(e.target.value)} placeholder="End"/></label>
        <button className="button" type="submit"><ScanLine size={14}/> Apply range</button>
      </form>
      {query.error && <Notice error>{query.error.message}</Notice>}
      {query.isFetching && <div className="panel-note">Reading the completed event stream…</div>}
      {d?.events.length ? <>
        <Chart label="Interactive kernel event timeline" option={option} height={group === "thread" ? Math.max(288, Math.min(13, new Set(d.events.map(threadKey)).size)*21+72) : 288} onClick={index => setPicked(d.events[index])}/>
        <div className="panel-note">{number(d.events.length,0)} plotted events of {number(d.count,0)} matching · seconds from kernel capture start{d.count > d.events.length && ' · narrow the filters for exact inspection'}.</div>
      </> : !query.isFetching && <Empty>No matching events in this range.</Empty>}
    </Panel>
    <div className="stitch-columns">
      <Panel title="eBPF event stream" aside={<DownloadLink href={path}>Raw capture</DownloadLink>}>
        <div className="table-wrapper"><table><thead><tr><th>Time (s)</th><th>CPU</th><th>TID</th><th>Event</th><th>Duration</th></tr></thead><tbody>
          {d?.events.slice(offset,offset+12).map((row,i) => <tr key={offset+i} className={picked === row ? "selected-row" : undefined}><td className="numeric">{number(((row.ts_ns ?? d.start)-d.start)/NS,6)}</td>
            <td className="numeric">{row.cpu ?? '—'}</td><td className="numeric">{row.tid ?? '—'}</td><td><button className="link" aria-pressed={picked === row} onClick={() => setPicked(row)}>{title(row.event ?? 'Unknown')}</button></td>
            <td>{intervalEvents.has(row.event ?? '') ? millis(row.duration_ns) : '—'}</td></tr>)}</tbody></table></div>
        {d && <Pagination offset={offset} limit={12} total={d.events.length} set={setOffset}/>}
      </Panel>
      <Panel title="Event inspector">{picked ? <dl className="details inspector">
        {Object.entries(picked).map(([k,v]) => <div key={k}><dt>{title(k)}</dt><dd>{v == null ? '—' : String(v)}</dd></div>)}</dl> : <Empty>Select a timeline mark or event row.</Empty>}</Panel>
    </div>
  </>
}

export function Findings({ findings, metrics, error, loading, download, onDiagnosis }: {
  findings: Finding[]; metrics?: Metrics; error: Error | null; loading: boolean; download?: string; onDiagnosis: (finding?: Finding) => void
}) {
  const [category,setCategory] = useState('')
  const [offset,setOffset] = useState(0)
  const [picked,setPicked] = useState<Finding>()
  const matching = findings.filter(f => !category || f.category === category).sort((a,b) => b.severity.ratio-a.severity.ratio)
  const selected = picked && matching.includes(picked) ? picked : matching[0]
  const window = metrics?.windows.find(w => w.index === selected?.window.index)
  const candidates = window?.entities.filter(e => e.tgid === selected?.process.tgid && e.tid != null) ?? []
  const rows = candidates.map(e => ({ e, wait: e.scheduler?.runnable_wait?.total_ns ?? e.procfs?.counters.runnable_wait_ns?.delta }))
    .filter(row => row.wait != null).sort((a,b) => b.wait!-a.wait!).slice(0,8)
  const scale = rows[0]?.wait ?? 0
  return <>
    <div className="grid-two">
      <Panel title="Observed runnable wait" aside={selected && <Badge>Window {selected.window.index}</Badge>}>
        {rows.length ? <div className="record-body bar-list">{rows.map(({ e, wait }) => <div key={`${e.tid}/${e.task_start_ticks ?? e.task_start_ns}`} className="bar-row">
          <span className="mono">TID {e.tid}</span><div className="bar-track"><span style={{width: `${scale ? wait!/scale*100 : 0}%`}}/></div><strong className="mono">{millis(wait)}</strong>
        </div>)}</div> : <Empty>No per-thread runnable waits in this finding’s window.</Empty>}
        <div className="panel-note">Recorded thread waits can overlap. Each bar represents a separate thread.</div>
      </Panel>
      <Panel title="Threshold evidence" aside={selected && <Status value={selected.evidence_quality.grade}/>}>
        {selected ? <div className="record-body">
          <h3>{title(selected.category)}</h3>
          <p className="muted mono">PID {selected.process.tgid} · window {selected.window.index} · {number(selected.severity.ratio,2)}× gate</p>
          <dl className="details">{selected.measurements.map((m,i) => <div key={i}><dt>{title(m.name)} · {m.source}</dt><dd>{number(m.value,4)} {m.unit}</dd></div>)}</dl>
          <p>{selected.investigation}</p><Notes title="Coverage and limitations" items={[...selected.evidence_quality.coverage_issues, ...selected.missing_evidence, ...selected.contradictory_evidence, ...selected.limitations]}/>
        </div> : <Empty>No threshold evidence is available for this selection.</Empty>}
      </Panel>
    </div>
    <Panel title="Ranked bottleneck contributors" aside={download && <DownloadLink href={download}>Export findings</DownloadLink>}>
      <div className="toolbar"><label className="inline-control">Category <select value={category} onChange={e => { setCategory(e.target.value); setOffset(0); setPicked(undefined) }}>
        <option value="">All categories</option>{[...new Set(findings.map(f => f.category))].map(x => <option key={x} value={x}>{title(x)}</option>)}</select></label></div>
      {error && <Notice error>{error.message}</Notice>}
      {!matching.length ? <Empty>{loading ? 'Loading detector results…' : 'No threshold findings in this selection. Check coverage before interpreting a quiet capture.'}</Empty> :
        <div className="table-wrapper"><table><thead><tr><th>Contributor</th><th>PID</th><th>Window</th><th>Severity ratio</th><th>Evidence</th><th>Diagnosis</th></tr></thead><tbody>
          {matching.slice(offset,offset+10).map((f,i) => <tr className={f === selected ? 'selected-row' : undefined} key={offset+i}>
            <td><button className="link" aria-pressed={f === selected} onClick={() => setPicked(f)}>{title(f.category)}</button></td>
            <td className="numeric">{f.process.tgid}</td><td className="numeric">{f.window.index}</td><td className="numeric">{number(f.severity.ratio,2)}×</td>
            <td><Status value={f.evidence_quality.grade}/></td><td><button className="button" onClick={() => onDiagnosis(f)}>Open diagnosis <ArrowRight size={13}/></button></td>
          </tr>)}</tbody></table></div>}
      <Pagination offset={offset} limit={10} total={matching.length} set={setOffset}/>
    </Panel>
  </>
}

function Notes({ title: heading, items }: { title: string; items: string[] }) {
  return <div className="note-list"><h3>{heading}</h3>{items.length ? <ul>{[...new Set(items)].map(item => <li key={item}>{item}</li>)}</ul> : <p className="muted">None reported.</p>}</div>
}
const nodeLabel = (node?: Node) => node ? node.text ?? (node.label ? title(node.label) : title(node.id.split('.').at(-1)!)) : 'Unknown evidence'

/** Sources with different coverage are diagnosed separately, so a window can hold more than one observation. */
export const observation = (d: Diagnosis) => `${d.process.tgid}/${d.window.index}/${d.window.sources.join('+')}`
const supported = (d: Diagnosis) => d.ranked_causes.some(c => c.rank_key[0] > 0)
/** A finding names a process and window only. Prefer the observation that explains something. */
export function findDiagnosis(diagnoses: Diagnosis[], scope: string) {
  const matching = diagnoses.filter(d => `${observation(d)}/`.startsWith(`${scope}/`))
  const pool = scope ? matching : diagnoses
  return pool.find(supported) ?? pool.find(d => d.ranked_causes.length) ?? pool[0]
}

const BOX = { width: 230, height: 44, columnGap: 95, rowGap: 14 }
/** Measurements on the left, symptoms above causes in the middle, open questions on the right. No edge crosses a box. */
export function graphLayout(nodes: Node[]) {
  const pick = (...kinds: string[]) => nodes.filter(n => kinds.includes(n.kind))
  const evidence = pick('measurement', 'counter_observation'), symptoms = pick('observed_symptom'), causes = pick('candidate')
  const shown = new Set([...evidence, ...symptoms, ...causes])
  const middle = [...symptoms, ...(symptoms.length && causes.length ? [null] : []), ...causes]
  const columns: (Node | null)[][] = [evidence, middle, nodes.filter(n => !shown.has(n))]
  const step = BOX.height + BOX.rowGap, rows = Math.max(1, ...columns.map(c => c.length))
  const places = new Map<string, { x: number; y: number }>()
  columns.forEach((items, column) => items.forEach((n, row) => {
    if (n) places.set(n.id, { x: column * (BOX.width + BOX.columnGap), y: (row + (rows - items.length) / 2) * step })
  }))
  return { places, width: 3 * BOX.width + 2 * BOX.columnGap, height: rows * step - BOX.rowGap }
}
/** Box sides that an edge leaves and enters, and the direction of its arrow. */
function connect(from: { x: number; y: number }, to: { x: number; y: number }) {
  const sideways = from.x !== to.x, forward = sideways ? to.x > from.x : to.y > from.y
  const side = (p: { x: number; y: number }, far: boolean) => sideways
    ? [p.x + (far ? BOX.width : 0), p.y + BOX.height / 2] : [p.x + BOX.width / 2, p.y + (far ? BOX.height : 0)]
  return [...side(from, forward), ...side(to, !forward), sideways ? 1 : 0]
}

export function Evidence({ initialScope, diagnoses, error, loading, download, inspect, kernel, theme }: {
  initialScope: string; diagnoses: Diagnosis[]; error: Error | null; loading: boolean; download?: string; inspect: (focus: Focus) => void; kernel: boolean; theme: string
}) {
  const [scope,setScope] = useState(initialScope)
  const [candidate,setCandidate] = useState('')
  const [node,setNode] = useState('')
  const chosen = findDiagnosis(diagnoses, scope)
  const candidates = chosen?.ranked_causes ?? []
  const rank = candidates.find(c => c.cause === candidate) ?? candidates[0]
  const witness = rank && chosen?.cases[rank.strongest_cases[0]]
  const cause = witness && witness.ranked_causes.find(c => c.cause === rank?.cause)
  const graph = witness?.graph
  const selected = graph?.nodes.find(x => x.id === node) ?? graph?.nodes.find(x => x.id === cause?.node)
  const graphOption = useMemo<ChartOption>(() => {
    const c = palette()
    const nodes = graph?.nodes ?? []
    const { places, width, height } = graphLayout(nodes)
    const color = (kind: string) => kind === 'measurement' ? c.accent : kind === 'candidate' ? c.blue : kind === 'missing' ? c.amber : c.purple
    const edges = graph?.edges ?? []
    const zoom = { type: 'inside' as const, filterMode: 'none' as const }
    return { animation: false, grid: { left: 14, right: 14, top: 14, bottom: 14 },
      xAxis: { type: 'value', min: 0, max: width, show: false }, yAxis: { type: 'value', min: 0, max: height, inverse: true, show: false },
      dataZoom: [{ ...zoom, xAxisIndex: 0 }, { ...zoom, yAxisIndex: 0 }],
      tooltip: { renderMode: 'richText', formatter: params => nodeLabel(nodes[Array.isArray(params) ? params[0].dataIndex : params.dataIndex]) },
      series: [
        { type: 'custom', silent: true, tooltip: { show: false }, clip: true, encode: { x: [0, 2], y: [1, 3] },
          data: edges.map(e => connect(places.get(e.source)!, places.get(e.target)!)),
          renderItem(params, api) {
            const [x1, y1] = api.coord([api.value(0), api.value(1)]), [x2, y2] = api.coord([api.value(2), api.value(3)])
            const sideways = api.value(4) === 1, edge = edges[params.dataIndex]
            const direction = Math.sign(sideways ? x2 - x1 : y2 - y1), active = edge.source === selected?.id || edge.target === selected?.id
            const tip = 9 * direction, bend = (sideways ? x2 - x1 : y2 - y1) / 2, stroke = active ? c.bright : c.text
            return { type: 'group', children: [
              { type: 'bezierCurve', shape: sideways
                ? { x1, y1, x2: x2 - tip, y2, cpx1: x1 + bend, cpy1: y1, cpx2: x2 - bend, cpy2: y2 }
                : { x1, y1, x2, y2: y2 - tip, cpx1: x1, cpy1: y1 + bend, cpx2: x2, cpy2: y2 - bend },
                style: { stroke, lineWidth: active ? 2 : 1.2, fill: undefined, opacity: active ? 1 : .55 } },
              { type: 'polygon', shape: { points: sideways ? [[x2, y2], [x2 - tip, y2 - 4.5], [x2 - tip, y2 + 4.5]] : [[x2, y2], [x2 - 4.5, y2 - tip], [x2 + 4.5, y2 - tip]] },
                style: { fill: stroke, opacity: active ? 1 : .75 } },
            ] }
          } },
        { type: 'custom', clip: true, encode: { x: 0, y: 1 }, data: nodes.map(n => ({ name: n.id, value: [places.get(n.id)!.x, places.get(n.id)!.y] })),
          renderItem(params, api) {
            const node = nodes[params.dataIndex]
            const [x, y] = api.coord([api.value(0), api.value(1)]), [right, bottom] = api.coord([Number(api.value(0)) + BOX.width, Number(api.value(1)) + BOX.height])
            // Two lines of bold 12px text. The tooltip and inspector show the full label.
            const fits = Math.floor((right - x - 14) / 7) * 2 - 6, text = `${params.dataIndex + 1} · ${nodeLabel(node)}`
            return { type: 'rect', shape: { x, y, width: right - x, height: bottom - y, r: 4 },
              style: { fill: color(node.kind), stroke: c.bright, lineWidth: node.id === selected?.id ? 3 : 0 }, textConfig: { position: 'inside' },
              textContent: { type: 'text', style: { text: text.length > fits ? `${text.slice(0, fits).trimEnd()}…` : text, fill: theme === 'dark' ? '#1b1c1a' : '#fff',
                fontWeight: 'bold', fontSize: 12, lineHeight: 15, align: 'center', verticalAlign: 'middle',
                width: right - x - 14, height: bottom - y - 8, overflow: 'break', lineOverflow: 'truncate' } } }
          } },
      ] }
  }, [graph, selected?.id, theme])
  return <>
    {error && <Notice error>{error.message}</Notice>}
    <div className="stitch-columns">
      <div className="stitch-stack">
      <Panel className="chart-panel evidence-graph" title={<><Waypoints size={17}/> Causal evidence graph</>} aside={graph && <span className="mono muted">{graph.nodes.length} nodes · {graph.edges.length} edges</span>}>
        {graph ? <><div className="graph-slot"><Chart option={graphOption} label="Evidence relationship graph" height={Math.max(220, graphLayout(graph.nodes).height + 28)} onClick={(_,name) => setNode(name)}/></div>
          <div className="panel-note">Numbers match the evidence list. Measurements are on the left, symptoms and possible causes in the middle, open questions on the right. Select a node to inspect it. Scroll to zoom and drag to move.</div></>
          : <Empty>{loading ? 'Loading diagnostic evidence…' : 'No candidate graph for this observation.'}</Empty>}
      </Panel>
      {graph && cause && chosen && <Panel title="Evidence attribution" aside={<Badge>{witness?.thread?.tid ? `TID ${witness.thread.tid}` : `PID ${chosen.process.tgid}`}</Badge>}>
        <div className="record-body">
          <Notes title="Observed symptoms" items={graph.nodes.filter(n => n.kind === 'observed_symptom').map(nodeLabel)}/>
          <Notes title="Supporting measurements" items={cause.supporting.map(key => {
            const n = graph.nodes.find(x => x.id === key)
            return `${nodeLabel(n)}${n?.value == null ? '' : ` · ${number(n.value,6)} ${n.unit ?? ''}`}`
          })}/>
          <Notes title="Contradictory evidence" items={cause.contradictory.map(key => nodeLabel(graph.nodes.find(x => x.id === key)))}/>
          <Notes title="Missing evidence and quality limits" items={[...cause.missing,...cause.quality_issues]}/>
          <Notes title="Alternative explanation" items={[cause.alternative]}/><Notes title="Next investigation" items={[cause.investigate]}/>
          {kernel && <button className="button primary" onClick={() => inspect({ start: chosen.window.start_monotonic_ns, end: chosen.window.end_monotonic_ns_exclusive, tid: witness?.thread?.tid })}>Inspect supporting timeline <ArrowRight size={15}/></button>}
        </div>
      </Panel>}
      </div>
      <div className="stitch-stack">
    <Panel title="Ranked hypotheses" aside={download && <DownloadLink href={download}>Export diagnosis</DownloadLink>}>
      {diagnoses.length ? <>
        <div className="toolbar"><label className="inline-control">Observation<select aria-label="Diagnostic observation" value={chosen ? observation(chosen) : ""} onChange={e => { setScope(e.target.value);setCandidate('');setNode('') }}>
          {!chosen && <option value="" disabled>Requested window unavailable</option>}
          {diagnoses.map(d => <option key={observation(d)} value={observation(d)}>PID {d.process.tgid} · window {d.window.index} · {d.window.sources.map(s => s === 'ebpf' ? 'eBPF' : s).join(' + ')} · {title(d.status)}</option>)}
        </select></label>{chosen && <Status value={chosen.status}/>}</div>
        {chosen && <div className="panel-note">Monotonic window {number(chosen.window.start_monotonic_ns/NS,6)}–{number(chosen.window.end_monotonic_ns_exclusive/NS,6)} s · process generation {chosen.process.process_start_ticks}</div>}
        {candidates.length ? <div className="candidate-list">{candidates.map((item,i) => <button className={rank?.cause === item.cause ? 'selected' : ''} key={item.cause} aria-pressed={rank?.cause === item.cause} onClick={() => { setCandidate(item.cause); setNode('') }}>
          <span className="mono">{i+1}</span><strong>{title(item.cause)}</strong><Badge tone={item.rank_key[0] ? 'green' : 'amber'}>{item.rank_key[0] ? 'Supported' : 'Tentative'}</Badge></button>)}</div>
          : <Empty>{chosen ? "Insufficient evidence to rank a cause in this window." : "No diagnostic report matches this finding’s process and window."}</Empty>}
      </> : <Empty>{loading ? 'Loading diagnostic evidence…' : 'Select a completed capture to inspect ranked explanations.'}</Empty>}
    </Panel>

      <Panel title="Node inspector" aside={selected && <Badge>{title(selected.kind)}</Badge>}>
        {graph && selected ? <div className="record-body">
          <label>Evidence node<select aria-label="Evidence node" value={selected.id} onChange={e => setNode(e.target.value)}>
            {graph.nodes.map((n,i) => <option key={n.id} value={n.id}>{i+1} · {title(n.kind)} · {nodeLabel(n)}</option>)}
          </select></label>
          <p><strong>{nodeLabel(selected)}</strong>{selected.value != null && <span className="numeric"> {number(selected.value,6)} {selected.unit}</span>}</p>
          <Notes title="Related evidence" items={graph.edges.filter(e => e.source === selected.id || e.target === selected.id).map(e =>
            `${nodeLabel(graph.nodes.find(n => n.id === e.source))} → ${title(e.relation)} → ${nodeLabel(graph.nodes.find(n => n.id === e.target))}`)}/>
        </div> : <Empty>Choose a hypothesis with a recorded evidence graph.</Empty>}
      </Panel>
      </div>
    </div>
  </>
}
