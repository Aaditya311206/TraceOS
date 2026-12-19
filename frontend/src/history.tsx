import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { ArrowRight, FlaskConical, Moon, Sun } from 'lucide-react'
import { type Comparison, type DiagnosticReport, type Distribution, type Finding, type Metrics, type Run, type Session, type Summary, analysisGet, get, isActive, runUrl, send, sessionUrl } from './api'
import { millis, mib, number, percent, processWindows, title } from './telemetry'
import { Badge, DownloadLink, Empty, MetricStrip, Notice, Pagination, Panel, Status } from './ui'

const origin = (run: Run) => run.run.includes('-replay.') ? 'Saved-capture replay' : run.environment === 'native' ? 'Native Ubuntu · independent run' : 'Historical WSL2 run'
const firstBenchmark = (runs: Run[]) => runs.find(r => r.exit_status === 0 && r.environment === 'native' && /^m71\./.test(r.run)) ?? runs.find(r => r.exit_status === 0 && /^m6\./.test(r.run))
const measure = (metric: string, value: number | null | undefined) => value == null ? '—' : metric.endsWith('_ns') ? millis(value)
  : metric.endsWith('_bytes') ? mib(value) : metric.includes('percent') ? percent(value) : metric === 'throughput_ops_s' ? `${number(value)} ops/s` : number(value,3)
const median = (v: number | Distribution) => typeof v === 'number' ? v : v.median

function ComparisonTable({ rows, paired }: { rows: Comparison['metric_changes']; paired?: boolean }) {
  return rows.length ? <div className="table-wrapper"><table><thead><tr><th>Metric</th><th>Baseline</th><th>Current</th><th>Difference</th><th>Change (%)</th>{paired && <th>Direction</th>}</tr></thead><tbody>
    {rows.map(m => <tr key={m.metric}><td>{title(m.metric)}</td><td className="numeric">{measure(m.metric, median(m.baseline))}
      {typeof m.baseline !== 'number' && m.baseline.n > 0 && <small className="subline">n={m.baseline.n} · MAD {measure(m.metric,m.baseline.mad)}<br/>{measure(m.metric,m.baseline.min)} to {measure(m.metric,m.baseline.max)}</small>}</td>
      <td className="numeric">{measure(m.metric,median(m.current))}
        {typeof m.current !== 'number' && m.current.n > 0 && <small className="subline">n={m.current.n} · MAD {measure(m.metric,m.current.mad)}<br/>{measure(m.metric,m.current.min)} to {measure(m.metric,m.current.max)}</small>}</td>
      <td className="numeric">{measure(m.metric,m.difference)}</td><td className="numeric">{percent(m.percent_change,2)}</td>
      {paired && <td>{m.direction ? <Badge tone={m.direction === 'improved' ? 'green' : m.direction === 'regressed' ? 'red' : ''}>{title(m.direction)}</Badge> : '—'}</td>}</tr>)}
  </tbody></table></div> : <Empty>No comparable observations for these metrics.</Empty>
}
type Change = Comparison['metric_changes'][number]
const applicationMetrics = ['request_p50_ns', 'request_p95_ns', 'request_p99_ns', 'throughput_ops_s']
function ComparisonPlot({ rows }: { rows: Change[] }) {
  const measured = rows.filter(row => median(row.baseline) != null && median(row.current) != null)
  const preferred = measured.filter(row => applicationMetrics.includes(row.metric))
  const plotted = (preferred.length ? preferred : measured).slice(0,4)
  return <Panel title="Measured baseline and candidate" aside={<span className="plot-legend"><i/>Baseline <i/>Candidate</span>}>
    {plotted.length ? <div className="comparison-bars">{plotted.map(m => {
      const a = median(m.baseline)!
      const b = median(m.current)!
      const scale = Math.max(a,b)
      return <div key={m.metric}>
        <h3>{title(m.metric)}</h3>
        {[a,b].map((v,i) => <div key={i} className="bar-row">
          <span>{i ? 'Candidate' : 'Baseline'}</span><div className="bar-track"><span className={i ? '' : 'baseline-bar'} style={{width:`${scale > 0 ? v/scale*100 : 0}%`}}/></div>
          <strong className="mono">{measure(m.metric,v)}</strong>
        </div>)}
      </div>
    })}</div> : <Empty>No matched observations to plot.</Empty>}
    {plotted.length > 0 && <div className="panel-note">Each metric uses its own scale. Bars show recorded summaries.</div>}
  </Panel>
}
function PairedStrip({ rows }: { rows: Change[] }) {
  return <MetricStrip label="Application outcomes" items={applicationMetrics.map((key,i) => {
    const row = rows.find(m => m.metric === key)
    return { label:['P50 latency','P95 latency','P99 latency','Throughput'][i],
      value:row ? `${measure(key,median(row.baseline))} → ${measure(key,median(row.current))}` : '—',
      detail:row?.percent_change == null ? 'Unavailable' : `${percent(row.percent_change,2)} · ${title(row.direction ?? 'observed change')}` }
  })}/>
}
function Limits({ notes }: { notes: string[] }) { return notes.length ? <ul className="limits">{[...new Set(notes)].map(s => <li key={s}>{s}</li>)}</ul> : null }
function Paired({ selected, mode = 'benchmark' }: { selected: Run; mode?: 'benchmark' | 'standard' | 'moderate' }) {
  const [scenario,setScenario] = useState('')
  const [direction,setDirection] = useState('')
  type Study = { application_result: string; status: string; comparable?: boolean; warnings?: string[]; inference: Comparison['inference']; metrics?: Record<string, Comparison['metric_changes'][number]> }
  const benchmark = useQuery({ queryKey: ['benchmark',selected.run], enabled: mode === 'benchmark', queryFn: ({ signal }) => get<Comparison>(runUrl(selected)+'/benchmark',signal) })
  const studies = useQuery({ queryKey: ['studies',selected.run,mode], enabled: mode !== 'benchmark',
    queryFn: ({ signal }) => get<Record<string,Study>>(runUrl(selected)+`/artifacts/${mode}/results.json`,signal) })
  const selectedKey = Object.keys(studies.data ?? {}).includes(scenario) ? scenario : Object.keys(studies.data ?? {})[0]
  const study = selectedKey ? studies.data?.[selectedKey] : undefined
  const values = mode === 'benchmark' ? benchmark.data?.metric_changes : study?.metrics ? Object.values(study.metrics) : undefined
  const inference = mode === 'benchmark' ? benchmark.data?.inference : study?.inference
  const outcome = mode === 'benchmark' ? benchmark.data?.application_result : study?.application_result
  const notes = mode === 'benchmark' ? [...(benchmark.data?.warnings ?? []),...(benchmark.data?.incompatibilities ?? []),...(benchmark.data?.limitations ?? [])] : study?.warnings ?? []
  const changes = benchmark.data?.finding_changes ?? []
  const error = mode === 'benchmark' ? benchmark.error : studies.error
  return <>
    {values && <PairedStrip rows={values}/>}
    <div className="grid-two">
      <ComparisonPlot rows={values ?? []}/>
      <Panel title="Paired application measurements" aside={<Badge>{origin(selected)}</Badge>}>
    {studies.data && mode !== 'benchmark' && <div className="toolbar"><label className="inline-control">Study<select value={selectedKey ?? ''} onChange={e => setScenario(e.target.value)}>
      {Object.keys(studies.data).map(s => <option key={s} value={s}>{title(s)}</option>)}</select></label></div>}
    {outcome && <div className="panel-note"><Status value={outcome}/> <span>Comparability · {(mode === 'benchmark' ? benchmark.data?.comparable_settings : study?.comparable) ? 'matched settings' : 'check report limitations'}</span></div>}
    {inference && <div className="inline-values padded"><span><b>{inference.p_value == null ? '—' : String(inference.p_value)}</b><small>p-value</small></span>
      <span><b>{number(inference.pairs,0)}</b><small>Paired runs</small></span><span><b>{inference.method ?? title(inference.status)}</b><small>Statistical method</small></span>
      {inference.median_change_interval_95?.length && <span><b>{inference.median_change_interval_95.map(x => number(x,3)).join(' to ')}</b><small>95% interval · primary metric units</small></span>}</div>}
    {error ? <Notice error>{error.message}</Notice> : !values && <Empty>Application measurements are unavailable for this selection.</Empty>}
    {changes.length > 0 && <div className="record-body"><h3>Changes in observed bottlenecks</h3><ul>{changes.map(c => <li key={c.name}>{title(c.name)} · {title(c.change)} · {c.observed_runs?.join(' → ')} runs</li>)}</ul></div>}
    <Limits notes={notes}/>
    </Panel>
    </div>
    {values && <Panel title="Measured metric differences" aside={<label className="inline-control">Direction<select value={direction} onChange={e => setDirection(e.target.value)}><option value="">All</option><option value="regressed">Regressions</option><option value="improved">Improvements</option></select></label>}>
      <ComparisonTable rows={values.filter(m => !direction || m.direction === direction)} paired/>
    </Panel>}
  </>
}

export function Regression({ sessions, baseline, setBaseline, runs }: { sessions: Session[]; baseline: string; setBaseline: (s: string) => void; runs: Run[] }) {
  const [current,setCurrent] = useState('')
  const [runId,setRunId] = useState('')
  const [mode,setMode] = useState<'benchmark'|'standard'|'moderate'>('benchmark')
  const [tab,setTab] = useState<'sessions'|'paired'>('sessions')
  const items = sessions.filter(s => !isActive(s))
  const compared = useMutation({ mutationFn: async ({ a,b }: { a: string; b: string }) => {
    const result = await send<Comparison>('/api/comparisons', { baseline: a, current: b })
    const evidence = await Promise.allSettled([a,b].flatMap(id => [
      analysisGet<Metrics>(sessionUrl(id)+'/metrics?limit=100'), analysisGet<Finding[]>(sessionUrl(id)+'/reports/detect'),
    ]))
    const values = evidence.map(res => res.status === 'fulfilled' ? res.value : null)
    const summaries = [values[0] as Metrics | null, values[2] as Metrics | null]
    const findings = [values[1] as Finding[] | null, values[3] as Finding[] | null].map(v => v ? new Set(v.filter(f => f.type === 'finding').map(f => f.category)) : null)
    const wait = summaries.map(m => {
      const w = m && m.windows.length === m.total_windows && processWindows(m.windows)
      const source = m?.quality.inputs.find(s => s.source === 'ebpf')
      return w && source?.families.scheduler?.coverage === 'no_reported_loss' ? w.reduce<number | null>((n,e) =>
        e.scheduler?.runnable_wait ? (n ?? 0) + e.scheduler.runnable_wait.total_ns : n, null) : null
    })
    return { a,b,result,findings,wait }
  } })
  const pair = compared.data?.a === baseline && compared.data?.b === current ? compared.data : undefined
  const selected = runs.find(r => runUrl(r) === runId) ?? firstBenchmark(runs)
  return <>
    <div className="tabs"><button className={tab==='sessions'?'chosen':''} onClick={() => setTab('sessions')}>Profiling sessions</button><button className={tab==='paired'?'chosen':''} onClick={() => setTab('paired')}>Paired experiments</button></div>
    {tab === 'sessions' ? <Panel title="Baseline vs. current">
      <div className="toolbar"><label>Baseline<select aria-label="Baseline session" value={baseline} onChange={e => setBaseline(e.target.value)}>
        <option value="">Choose baseline</option>{items.map(s => <option key={s.id} value={s.id}>{s.name} · {s.workload}</option>)}</select></label>
        <label>Current<select aria-label="Current session" value={current} onChange={e => setCurrent(e.target.value)}>
          <option value="">Choose current</option>{items.map(s => <option key={s.id} value={s.id}>{s.name} · {s.workload}</option>)}</select></label>
        <button className="button primary" disabled={!baseline || !current || baseline === current || compared.isPending} onClick={() => compared.mutate({ a: baseline, b: current })}>Compare sessions</button>
      </div>
      {compared.error && <Notice error>{compared.error.message}</Notice>}
      {!pair && <Empty>{compared.isPending ? 'Comparing recorded sessions…' : 'Choose two ended sessions with matching workload and capture settings.'}</Empty>}
      <div className="panel-note">Use paired experiments for independent application throughput and latency measurements.</div>
    </Panel> : null}
    {tab === 'sessions' && pair && <>
      <div className="grid-two">
      <ComparisonPlot rows={pair.result.metric_changes}/>
      <Panel title="Scheduler and finding changes">

        <div className="panel-note"><Badge tone={pair.result.comparable_settings?'green':'amber'}>{pair.result.comparable_settings ? 'Comparable settings · descriptive' : 'Incompatible settings'}</Badge></div>
        <div className="record-body">
          <p>Observed runnable time · baseline {millis(pair.wait[0])} · current {millis(pair.wait[1])}{pair.result.comparable_settings && pair.wait.every(x => x != null) && ` · difference ${millis(pair.wait[1]! - pair.wait[0]!)}`}</p>
          <p>{pair.result.comparable_settings && pair.findings[0] && pair.findings[1] ?
            `Current-only findings: ${[...pair.findings[1]].filter(x => !pair.findings[0]!.has(x)).map(title).join(', ') || 'none observed'}. Baseline-only findings: ${[...pair.findings[0]].filter(x => !pair.findings[1]!.has(x)).map(title).join(', ') || 'none observed'}.`
            : 'Finding changes are unavailable for this comparison.'}</p></div>
        <Limits notes={pair.result.limitations ?? []}/>
      </Panel>
      </div>
      <Panel title="Measured metric differences"><ComparisonTable rows={pair.result.metric_changes}/></Panel>
    </>}
    {tab === 'paired' && <>
      <Panel title="Experiment source"><div className="toolbar"><label>Verification run<select aria-label="Paired verification run" value={selected ? runUrl(selected) : ''} onChange={e => setRunId(e.target.value)}>
        <option value="">Choose run</option>{runs.filter(r => !r.run.includes('-replay.')).map(r => <option key={runUrl(r)} value={runUrl(r)}>{r.run} · {r.environment}</option>)}</select></label>
        <label>Experiment<select value={mode} onChange={e => setMode(e.target.value as typeof mode)}><option value="benchmark">Repeated throughput</option><option value="standard">Standard workload matrix</option><option value="moderate">Moderate workload matrix</option></select></label></div></Panel>
      {selected && <Paired selected={selected} mode={mode}/>}
    </>}
  </>
}

function Score({ summary }: { summary: Summary | null }) {
  return summary ? <div className="score-grid">{[
    {label:'Coverage', value:summary.coverage, n:summary.qualified, total:summary.total},
    {label:'Precision', value:summary.precision, n:summary.counts.true_positive, total:summary.counts.true_positive+summary.counts.false_positive},
    {label:'Qualified recall', value:summary.recall_among_qualified, n:summary.counts.true_positive, total:summary.counts.true_positive+summary.counts.false_negative},
    {label:'Qualified correctness', value:summary.correctness_among_qualified, n:summary.counts.true_positive+summary.counts.true_negative, total:summary.qualified},
  ].map(({label,value,n,total}) => <div key={label}><span>{label}</span><strong className="numeric">{value == null ? 'Undefined' : percent(value*100,2)}</strong><span className="mono">{n}/{total}</span></div>)}
    {Object.entries(summary.counts).map(([key,count]) => <div key={key}><span>{title(key)}</span><strong className="numeric">{count}</strong></div>)}</div> : <Empty>No qualified diagnostic report was recorded.</Empty>
}
type PairedEffect = { n: number; median: number | null; interval: [number, number] | null }
type EngineeringWorkload = {
  modes: Record<string, { n: number; throughput?: Distribution; p95_ns?: Distribution }>
  comparisons: Record<string, Record<string, PairedEffect>>
}
type HeldOut = { phase: Summary; by_design: Record<string, Summary> }

const modes: Record<string,string> = {
  A: 'Workload alone', B: 'CLI procfs', C: 'Scheduler eBPF', D: 'FastAPI procfs', E: 'FastAPI + Chromium',
}
const contrasts: Record<string,string> = {
  'B-A': 'CLI vs workload alone', 'C-A': 'Scheduler eBPF vs workload alone',
  'D-A': 'FastAPI vs workload alone', 'E-A': 'FastAPI + Chromium vs workload alone',
  'E-D': 'Incremental Chromium cost vs FastAPI',
}

function EngineeringReport({ run }: { run: Run }) {
  const [workload,setWorkload] = useState<'worker'|'server'>('worker')
  const base = runUrl(run)
  const inventory = useQuery({queryKey:['run-artifacts',base], queryFn:({signal})=>get<{artifacts: {path:string}[]}>(base,signal)})
  const artifact = (name:string) => base + '/artifacts/' + name
  const hasSummary = inventory.data?.artifacts.some(a=>a.path==='summary.json')
  const hasHoldout = inventory.data?.artifacts.some(a=>a.path==='held-out.json')
  const summary = useQuery({queryKey:['engineering-summary',base],enabled:!!hasSummary,
    queryFn:({signal})=>get<Record<'worker'|'server',EngineeringWorkload>>(artifact('summary.json'),signal)})
  const heldOut = useQuery({queryKey:['engineering-held-out',base],enabled:!!hasHoldout,
    queryFn:({signal})=>get<HeldOut>(artifact('held-out.json'),signal)})
  const report = summary.data?.[workload]
  const measured = Object.entries(report?.modes ?? {})
  const effectRows = Object.entries(report?.comparisons ?? {})
  const peak = Math.max(0,...measured.map(([,m])=>m.throughput?.median ?? 0))
  const interval = (v?: PairedEffect) => v?.interval ? v.interval.map(n=>percent(n,2)).join(' to ') : '—'
  return <>
    {inventory.error && <Notice error>{inventory.error.message}</Notice>}
    <div className="grid-two">
      <Panel title="Throughput by profiling condition" aside={hasSummary && <DownloadLink href={artifact('summary.json')}>Summary JSON</DownloadLink>}>
        <div className="toolbar"><label className="inline-control">Workload<select value={workload} onChange={e=>setWorkload(e.target.value as typeof workload)}>
          <option value="worker">Uncapped worker</option><option value="server">Fixed-rate server</option>
        </select></label></div>
        {summary.error ? <Notice error>{summary.error.message}</Notice> : measured.length ? <div className="record-body bar-list">
          {measured.map(([mode,m])=><div className="engineering-bar" key={mode}><div><strong>{modes[mode] ?? mode}</strong><span className="mono muted">{m.n} measured</span></div>
            <div className="bar-row"><span className="mono">{mode}</span><div className="bar-track"><span style={{width:`${peak && m.throughput?.median != null ? m.throughput.median/peak*100 : 0}%`}}/></div><strong className="mono">{measure('throughput_ops_s',m.throughput?.median)}</strong></div>
          </div>)}
        </div> : <Empty>{inventory.isPending || summary.isFetching ? 'Loading engineering measurements…' : 'No engineering summary is available for this run.'}</Empty>}
        <div className="panel-note">{workload === 'worker' ? 'Median completed operations per second.' : 'Median verified replies per second at the offered rate.'}</div>
      </Panel>
      <Panel title="Held-out diagnostic evaluation" aside={hasHoldout && <DownloadLink href={artifact('held-out.json')}>Held-out JSON</DownloadLink>}>
        {heldOut.error ? <Notice error>{heldOut.error.message}</Notice> : heldOut.data ? <>
          <div className="panel-note">Independent held-out phase verdicts · {heldOut.data.phase.qualified}/{heldOut.data.phase.total} qualified</div>
          <Score summary={heldOut.data.phase}/>
          <details className="record"><summary>Results by workload and design</summary><ul className="limits">
            {Object.entries(heldOut.data.by_design).map(([key,s])=><li key={key}>{title(key.replace('/',' · '))} · {s.qualified}/{s.total} qualified · {s.counts.false_negative} false negatives · {s.counts.inconclusive} inconclusive</li>)}
          </ul></details>
        </> : <Empty>{heldOut.isFetching ? 'Loading held-out verdicts…' : 'No held-out verdicts are available for this run.'}</Empty>}
      </Panel>
    </div>
    {effectRows.length > 0 && <Panel title="Paired profiling overhead">
      <div className="table-wrapper"><table><thead><tr><th>Contrast</th><th>Throughput loss</th><th>95% interval</th><th>Pairs</th>
        {workload==='server' && <><th>P95 increase</th><th>95% interval</th><th>P95 pairs</th></>}</tr></thead>
        <tbody>{effectRows.map(([key,metrics])=><tr key={key}><td>{contrasts[key] ?? key}</td>
          <td className="numeric">{percent(metrics.throughput?.median,2)}</td><td className="numeric">{interval(metrics.throughput)}</td><td className="numeric">{number(metrics.throughput?.n,0)}</td>
          {workload==='server' && <><td className="numeric">{percent(metrics.p95_ns?.median,2)}</td><td className="numeric">{interval(metrics.p95_ns)}</td><td className="numeric">{number(metrics.p95_ns?.n,0)}</td></>}
        </tr>)}</tbody></table></div>
      <div className="panel-note">Median paired changes. Positive values indicate throughput loss or increased latency. Download the summary for all measured percentiles.</div>
    </Panel>}
  </>
}

export function Benchmarks({ runs, open }: { runs: Run[]; open: (id: string) => void }) {
  const [filter,setFilter] = useState('')
  const [offset,setOffset] = useState(0)
  const [id,setId] = useState('')
  const shown = runs.filter(r => !filter || (filter === 'replay' ? r.run.includes('-replay.') : r.environment === filter && !r.run.includes('-replay.')))
  const r = shown.find(row => runUrl(row)===id) ?? (filter ? shown[0] : firstBenchmark(shown) ?? shown[0])
  const engineering = !!r && /^m10-(?:full|smoke)\./.test(r.run)
  const query = useQuery({ queryKey: ['diagnostic-scores', r?.environment, r?.run], enabled: !!r && !engineering,
    queryFn: ({ signal }) => get<DiagnosticReport>(runUrl(r!)+'/diagnostics',signal) })
  const viewable = r?.exit_status === 0 && /^m(?:7|71)\./.test(r.run)
  return <>
    <Panel title={<><FlaskConical size={17}/> Verification runs</>} aside={viewable && <button className="button" onClick={() => open(runUrl(r))}>Inspect trials <ArrowRight size={14}/></button>}>
      <div className="toolbar"><label>Provenance<select value={filter} onChange={e => { setFilter(e.target.value);setId('');setOffset(0) }}>
        <option value="">All sources</option><option value="native">Native Ubuntu</option><option value="wsl2">Historical WSL2</option><option value="replay">Saved-capture replay</option></select></label>
        <label>Verification run<select aria-label="Verification run" value={r ? runUrl(r) : ''} onChange={e => setId(e.target.value)}><option value="">Choose run</option>
          {shown.map(row => <option key={runUrl(row)} value={runUrl(row)}>{row.run} · {origin(row)}</option>)}</select></label>
        {r && <Badge tone={r.exit_status === 0 ? 'green' : 'amber'}>Exit {r.exit_status ?? 'Unavailable'}</Badge>}</div>
    </Panel>
    {r && engineering && <EngineeringReport key={runUrl(r)} run={r}/>}
    {r && r.exit_status === 0 && /^m(?:6|71)\./.test(r.run) && <Paired selected={r}/>}
    {r && !engineering && <Panel title="Diagnostic evaluation" aside={<DownloadLink href={runUrl(r)+'/diagnostics'}>Evaluation JSON</DownloadLink>}>
      {query.error && <Notice error>{query.error.message}</Notice>}
      {query.data && <><div className="panel-note">{origin(r)}{query.data.provenance.run && ` · source ${query.data.provenance.run}`}
        {query.data.reported_case_metrics && ` · ${query.data.reported_case_metrics.qualified} qualified / ${query.data.reported_case_metrics.total} measured`}</div>
        <Score summary={query.data.reported_case_metrics}/>{Object.entries(query.data.matrices).map(([name,matrix]) => <details className="record" key={name}>
          <summary><strong>{title(name)} design</strong><span>{matrix.metrics ? `${matrix.metrics.qualified}/${matrix.metrics.total} qualified` : title(matrix.status)}</span></summary>
          <Score summary={matrix.metrics}/>{matrix.studies?.length ? <ul className="limits">{matrix.studies.map((study,i) => <li key={i}>
            {title(study.scenario ?? 'Study')} · {study.metrics ? `${study.metrics.counts.false_negative} false negatives · ${study.metrics.counts.inconclusive} inconclusive` : title(study.status)}</li>)}</ul> : null}</details>)}</>}
    </Panel>}
    <Panel title="Benchmark run ledger" aside={<span className="mono muted">{shown.length} local runs</span>}>
      {shown.length ? <div className="table-wrapper"><table><thead><tr><th>Run ID</th><th>Provenance</th><th>Verification</th></tr></thead><tbody>
        {shown.slice(offset,offset+12).map(row => <tr key={runUrl(row)} className={row === r ? "selected-row" : undefined}>
          <td><button className="link mono" aria-pressed={row === r} onClick={() => setId(runUrl(row))}>{row.run}</button></td>
          <td>{origin(row)}</td><td><Badge tone={row.exit_status === 0 ? 'green' : 'amber'}>Exit {row.exit_status ?? 'unavailable'}</Badge></td>
        </tr>)}
      </tbody></table></div> : <Empty>No verification runs are available. Local profiling is ready from Live Profiler.</Empty>}
      {shown.length > 0 && <Pagination offset={offset} limit={12} total={shown.length} set={setOffset}/>}
    </Panel>
  </>
}

export function Settings({ session,theme,setTheme }: { session?: Session; theme: string; setTheme: (s: 'dark'|'light') => void }) {
  const caps = useQuery({ queryKey: ['capabilities'], queryFn: ({ signal }) => get<{
    procfs: { available: boolean; details: string | null }; kernel: { collector_built: boolean; btf_readable: boolean; attachment_status: string; families: string[] }
  }>('/api/capabilities',signal) })
  return <div className="stitch-columns">
    <div className="stitch-stack">
      <Panel title="Collection configuration" aside={<Badge>Read-only</Badge>}>
        <dl className="details inspector"><div><dt>Selected session</dt><dd>{session?.name ?? '—'}</dd></div>
          <div><dt>Procfs sampling interval</dt><dd>{session ? `${session.interval_ms} ms` : '—'}</dd></div>
          <div><dt>Requested duration</dt><dd>{session ? `${session.duration_seconds} s` : '—'}</dd></div>
          <div><dt>Kernel capture</dt><dd>{session ? session.kernel_capture_attached ? 'Imported' : 'No attachment' : '—'}</dd></div>
        </dl>
      </Panel>
      <Panel title="Appearance"><div className="toolbar">
        <button className={`button ${theme==='light'?'primary':''}`} aria-pressed={theme==='light'} onClick={() => setTheme('light')}><Sun size={16}/> Light theme</button>
        <button className={`button ${theme==='dark'?'primary':''}`} aria-pressed={theme==='dark'} onClick={() => setTheme('dark')}><Moon size={16}/> Dark theme</button>
      </div><div className="panel-note">Appearance is saved in this browser.</div></Panel>
    </div>
    <Panel title="Kernel capabilities">
      {caps.error && <Notice error>{caps.error.message}</Notice>}
      {caps.isPending && <Empty>Checking local instrumentation…</Empty>}
      {caps.data && <><dl className="details inspector">
        <div><dt>Procfs</dt><dd><Badge tone={caps.data.procfs.available?'green':''}>{caps.data.procfs.available?'Available':'Unavailable'}</Badge></dd></div>
        <div><dt>Kernel BTF</dt><dd><Badge tone={caps.data.kernel.btf_readable?'green':''}>{caps.data.kernel.btf_readable?'Readable':'Unavailable'}</Badge></dd></div>
        <div><dt>Collector build</dt><dd>{caps.data.kernel.collector_built?'Available':'Unavailable'}</dd></div>
        <div><dt>Family candidates</dt><dd>{caps.data.kernel.families.join(', ') || '—'}</dd></div>
      </dl><div className="panel-note">The external collector evaluates hook attachment per capture.</div>
      {caps.data.procfs.details && <pre className="panel-note">{caps.data.procfs.details}</pre>}</>}
    </Panel>
  </div>
}
