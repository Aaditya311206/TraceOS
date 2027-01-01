import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, ArrowUpRight, AudioWaveform, Clock3, Database, Filter, Gauge, GitCompareArrows, Grid2X2, ListTree, Network, PanelLeftClose, PanelLeftOpen, Plus, SlidersHorizontal, SquareTerminal, Waypoints } from 'lucide-react'
import { type AggregateEnd, type AggregateMeta, type Diagnosis, type Finding, type Metrics, type Page, type RecordBase, type Run, type Session, type Trial, type WindowRecord, analysisGet, get, isActive, readRecords, runUrl, sessionUrl, trialUrl } from './api'
import { Benchmarks, Regression, Settings } from './history'
import { Evidence, Findings, Timeline, type Focus } from './investigation'
import { Explorer, History, Profiler } from './profiling'
import { Overview } from './overview'
import { Badge, Empty, Notice } from './ui'
import { useLive } from './telemetry'

const navigation = [
  ['overview', 'Overview', Grid2X2], ['live', 'Live Profiler', Activity], ['processes', 'Process Explorer', ListTree],
  ['timeline', 'Event Timeline', AudioWaveform], ['findings', 'Bottleneck Analysis', Filter], ['diagnosis', 'Root-Cause Analysis', Waypoints],
  ['regression', 'Regression Comparison', GitCompareArrows], ['history', 'Session History', Clock3],
  ['benchmarks', 'Benchmarks', Gauge], ['settings', 'Settings', SlidersHorizontal],
] as const
type Route = typeof navigation[number][0]
const route = (): Route => navigation.find(x => '#' + x[0] === location.hash)?.[0] ?? 'overview'
const stored = (key: string) => localStorage.getItem(`traceos:${key}`) ?? ''
export function App() {
  const [page, setPage] = useState(route)
  const [collapsed, setCollapsed] = useState(stored('collapsed') === 'true')
  const [theme, rememberTheme] = useState(stored('theme') === 'dark' ? 'dark' : 'light')
  const [source, setSource] = useState(stored('source'))
  const [trialKey, setTrialKey] = useState(stored('trial'))
  const [profileTarget, setProfileTarget] = useState<{ pid: number; thread?: { id: number; start_ticks: number } }>()
  const [baseline, setBaseline] = useState(stored('baseline'))
  const [diagnosticScope, setDiagnosticScope] = useState('')
  const [focus, setFocus] = useState<Focus | undefined>()
  const [scope, setScope] = useState('all')
  const client = useQueryClient()
  useEffect(() => {
    const update = () => { setPage(route()); window.scrollTo(0, 0) }
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem('traceos:theme', theme) }, [theme])
  useEffect(() => { localStorage.setItem('traceos:collapsed', String(collapsed)) }, [collapsed])
  useEffect(() => { localStorage.setItem('traceos:source', source) }, [source])
  useEffect(() => { localStorage.setItem('traceos:trial', trialKey) }, [trialKey])
  useEffect(() => { localStorage.setItem('traceos:baseline', baseline) }, [baseline])
  const setTheme = (next: 'light' | 'dark') => { document.documentElement.dataset.theme = next; rememberTheme(next) }
  const go = (id: Route) => { location.hash = id; setPage(id) }

  const health = useQuery({ queryKey: ['health'], queryFn: ({ signal }) => get<{ status: string }>('/api/health', signal), refetchInterval: 7000 })
  const sessions = useQuery({ queryKey: ['sessions'], queryFn: ({ signal }) => get<Page<Session>>('/api/sessions?limit=100', signal), refetchInterval: 3000 })
  const runs = useQuery({ queryKey: ['runs'], queryFn: ({ signal }) => get<Run[]>('/api/runs', signal) })
  const sessionList = sessions.data?.items ?? []
  const archiveRuns = (runs.data ?? []).filter(r => r.exit_status === 0 && /^m(?:7|71)\./.test(r.run))
  const activeId = source || (sessionList[0] ? sessionList[0].id : archiveRuns[0] ? runUrl(archiveRuns[0]) : '')
  const run = archiveRuns.find(r => runUrl(r) === activeId)
  const selected = useQuery({ queryKey: ['session', activeId], enabled: !!activeId && !activeId.startsWith('/'),
    queryFn: ({ signal }) => get<Session>(sessionUrl(activeId), signal), refetchInterval: query => isActive(query.state.data) ? 1800 : false })
  const session = selected.data ?? sessionList.find(s => s.id === activeId)
  // The browser can remember a capture that was deleted or belongs to another state directory.
  const sourceGone = source.startsWith('/') ? runs.isSuccess && !run : !!source && !!selected.error?.message.startsWith('404')
  useEffect(() => { if (sourceGone) setSource('') }, [sourceGone])
  const trials = useQuery({ queryKey: ['trials', activeId], enabled: !!run, queryFn: ({ signal }) => get<Trial[]>(`${activeId}/trials`, signal) })
  const availableTrials = (trials.data ?? []).filter(t => t.assets.includes('aggregate') && !t.warmup)
  const trialId = (t: Trial) => `${t.level}/${t.study}/${t.trial}`
  const trial = availableTrials.find(t => trialId(t) === trialKey)
    ?? availableTrials.find(t => t.level === 'standard' && t.scenario === 'cpu' && t.condition === 'B') ?? availableTrials[0]
  const archived = run && trial ? trialUrl(run, trial) : undefined
  const terminal = session && !isActive(session)
  const evidenceId = archived || (terminal ? sessionUrl(session.id) : undefined)
  const kernelPath = archived && trial?.assets.includes('kernel') ? archived + '/kernel' : session?.kernel_capture_attached ? sessionUrl(session.id) + '/captures/kernel.ndjson' : undefined
  const metrics = useQuery({ queryKey: ['metrics', evidenceId, session?.kernel_capture_attached], enabled: !!evidenceId && ['overview','processes','timeline','findings','diagnosis','live'].includes(page),
    queryFn: async ({ signal }): Promise<Metrics> => {
      if (!archived) {
        const first = await analysisGet<Metrics>(evidenceId + '/metrics?limit=100', signal)
        const windows = [...first.windows]
        for (let offset = 100; offset < Math.min(first.total_windows, 300); offset += 100) {
          windows.push(...(await analysisGet<Metrics>(evidenceId + `/metrics?limit=100&offset=${offset}`, signal)).windows)
        }
        return { ...first, windows }
      }
      const records = await readRecords<AggregateMeta | AggregateEnd | WindowRecord>(archived + '/aggregate', signal)
      const windows = records.filter((r): r is WindowRecord => r.type === 'window')
      return { metadata: records[0] as AggregateMeta, quality: records.at(-1) as AggregateEnd, windows, total_windows: windows.length }
    } })
  const report = <T extends RecordBase>(kind: 'detect' | 'diagnose', enabled: boolean) => ({
    queryKey: [kind, evidenceId, session?.kernel_capture_attached], enabled: !!evidenceId && enabled && (!archived || trial!.assets.includes(kind)),
    queryFn: async ({ signal }: { signal: AbortSignal }) => archived ? readRecords<T>(archived + '/' + kind, signal)
      : analysisGet<T[]>(evidenceId + '/reports/' + kind, signal),
  })
  const detect = useQuery(report<Finding>('detect', ['overview','findings','processes'].includes(page)))
  const diagnose = useQuery(report<Diagnosis>('diagnose', ['overview','diagnosis'].includes(page)))
  const findings = useMemo(() => (detect.data ?? []).filter(r => r.type === 'finding'), [detect.data])
  const diagnoses = useMemo(() => (diagnose.data ?? []).filter(r => r.type === 'process_diagnosis'), [diagnose.data])
  const live = useLive(session)
  useEffect(() => {
    if (live.end && live.end.id === session?.id) {
      client.setQueryData(['session', session.id], live.end)
      void client.invalidateQueries({ queryKey: ['sessions'] })
    }
  }, [live.end, session?.id, client])
  function choose(id: string) { setDiagnosticScope(''); setSource(id); setTrialKey(''); setFocus(undefined); setScope('all') }
  function openLive(id: string) { choose(id); go('live') }
  function openDiagnosis(finding?: Finding) {
    setDiagnosticScope(finding ? `${finding.process.tgid}/${finding.window.index}` : '')
    go('diagnosis')
  }
  function inspectTimeline(value: Focus) { setFocus(value); go('timeline') }

  const section = navigation.find(row => row[0] === page)!
  const showSource = ['overview','timeline','findings','diagnosis'].includes(page)
  return <div className={`shell ${collapsed ? 'collapsed' : ''}`}>
    <a className="skip-link" href="#main-content" onClick={e => { e.preventDefault(); document.getElementById("main-content")?.focus() }}>Skip to main content</a>
    <aside className="sidebar" aria-label="Workspace navigation">
      <a href="#overview" className="wordmark" aria-label="TraceOS home"><span className="mark"><Activity size={15}/></span><b>TraceOS</b><small>Profiler</small></a>
      <div className="workspace"><i className="connection-dot" data-online={health.isSuccess}/><span>Local workspace</span><span className="rail-context">Linux</span></div>
      <nav aria-label="Primary">
        {navigation.map(([key, label, Icon]) =>
          <a key={key} href={`#${key}`} aria-current={page === key ? 'page' : undefined} title={label} aria-label={label}><Icon size={17}/><span>{label}</span></a>
        )}
      </nav>
      <div className="sidebar-foot"><span><SquareTerminal size={14}/> Local collector</span><button title={collapsed ? 'Expand navigation' : 'Collapse navigation'} aria-label={collapsed ? 'Expand navigation' : 'Collapse navigation'} onClick={() => setCollapsed(!collapsed)}>{collapsed ? <PanelLeftOpen size={17}/> : <PanelLeftClose size={17}/>}</button></div>
    </aside>
    <div className="workspace-main">
      <header className="topbar"><div className="crumb"><h1>{section[1]}</h1><span className="slash" aria-hidden="true">/</span><span className="mono context-name">{session?.name ?? (run ? run.run : 'Local workspace')}</span></div>
        <div className="top-actions"><Badge tone={health.isSuccess ? 'green' : health.isError ? 'red' : ''}>{health.isSuccess ? 'Backend connected' : health.isError ? 'Backend offline' : 'Connecting'}</Badge>
          {page !== 'processes' && <button className="button attach-pid" onClick={() => go('processes')}><SquareTerminal size={15}/> Attach PID</button>}
          <button className="button primary" onClick={() => { if (page === 'live') document.getElementById('profile-pid')?.focus(); else go('live') }}><Plus size={15}/> Start capture</button></div></header>
      <main id="main-content" data-page={page} tabIndex={-1}>
        {showSource && <div className="context-bar">
          <div className="source-controls">
            <label><span>Evidence source</span><select aria-label="Evidence source" value={activeId} onChange={e => choose(e.target.value)}>
              <option value="" disabled>Select a capture</option>
              {sessionList.length > 0 && <optgroup label="Profiling sessions">{sessionList.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}</optgroup>}
              {archiveRuns.length > 0 && <optgroup label="Verification captures">{archiveRuns.map(r => <option key={r.run} value={runUrl(r)}>{r.environment === 'native' ? 'Native Ubuntu' : 'WSL2'} · {r.run}</option>)}</optgroup>}
            </select></label>
            {run && <label><span>Trial</span><select aria-label="Trial" value={trial ? trialId(trial) : ''} onChange={e => { setTrialKey(e.target.value); setDiagnosticScope(''); setFocus(undefined); setScope('all') }}>
              {!availableTrials.length && <option value="">No completed trials</option>}
              {availableTrials.map(t => <option key={trialId(t)} value={trialId(t)}>{t.level} · {t.scenario} · {t.trial} · {t.condition}</option>)}
            </select></label>}
          </div>
          {(run || session) && <div className="source-line"><Badge tone={isActive(session) ? 'green' : ''}>{run ? run.environment === 'native' ? 'Native Ubuntu · archived capture' : 'WSL2 · historical capture' : isActive(session) ? 'Live procfs' : session?.kernel_capture_attached ? 'Completed · imported eBPF' : 'Completed · procfs'}</Badge>
            {metrics.data?.metadata.kernel_event_order && <span>Offline event ordering</span>}
          </div>}
        </div>}
        {health.isError && <Notice error>Unable to reach TraceOS. Check the local backend and CLI configuration. <button className="link" onClick={() => void health.refetch()}>Retry</button></Notice>}
        {showSource && (metrics.error || trials.error || selected.error) && <Notice error>{(metrics.error || trials.error || selected.error)?.message}</Notice>}
        {showSource && !session && !run && (sessions.isPending || runs.isPending) && <Empty>Loading data sources…</Empty>}
        {page === 'overview' && <Overview theme={theme} metrics={metrics.data} live={live} active={isActive(session)} sessions={sessionList}
          findings={findings} diagnoses={diagnoses} scope={scope} setScope={setScope} open={openLive} go={go} openDiagnosis={openDiagnosis} />}
        {page === 'live' && <Profiler target={profileTarget} selected={session} onSelect={openLive} live={live} metrics={metrics.data} theme={theme}/>}
        {page === 'processes' && <Explorer metrics={metrics.data} findings={findings} inspect={(pid,thread) => { setProfileTarget({pid,thread}); go('live') }}/>}
        {page === 'timeline' && <Timeline key={kernelPath} path={kernelPath} focus={focus} theme={theme}/>}
        {page === 'findings' && <Findings key={evidenceId} metrics={metrics.data} findings={findings} error={detect.error} loading={detect.isFetching}
          download={archived ? archived + '/detect' : terminal ? sessionUrl(session.id) + '/reports/detect?download=true' : undefined} onDiagnosis={openDiagnosis}/>}
        {page === 'diagnosis' && <Evidence key={`${evidenceId}/${diagnosticScope}`} initialScope={diagnosticScope} diagnoses={diagnoses} error={diagnose.error} loading={diagnose.isFetching} kernel={!!kernelPath}
          download={archived ? archived + '/diagnose' : terminal ? sessionUrl(session.id) + '/reports/diagnose?download=true' : undefined} inspect={inspectTimeline} theme={theme}/>}
        {page === 'history' && <History selected={session} onSelect={choose} open={openLive} baseline={baseline} selectBaseline={id => { setBaseline(id); go('regression') }}/>}
        {page === 'regression' && <Regression sessions={sessionList} baseline={baseline} setBaseline={setBaseline} runs={runs.data ?? []}/>}
        {page === 'benchmarks' && <Benchmarks runs={runs.data ?? []} open={id => { choose(id); go('overview') }}/>}
        {page === 'settings' && <Settings session={session} theme={theme} setTheme={setTheme}/>}
        <footer className="footer"><span><Database size={13}/> TraceOS local analysis</span><a href="/api/capabilities" target="_blank" rel="noreferrer">Collector capabilities <ArrowUpRight size={12}/></a><span><Network size={13}/> Localhost</span></footer>
      </main>
    </div>
  </div>
}
