export type Status = 'running' | 'stopping' | 'completed' | 'stopped' | 'failed' | 'interrupted'
export interface Process { id: number; name: string; state: string; start_ticks: number }
export interface Session {
  id: string; name: string; workload: string; status: Status; started: number; ended: number | null
  reason: string | null; duration_seconds: number; interval_ms: number; kernel_capture_attached: boolean
  targets: { pid: number; start_ticks: number; threads: Process[] }[]
}
export interface Page<T> { items: T[]; total: number }
export interface Run { environment: 'native' | 'wsl2'; run: string; exit_status: number | null }
export interface Trial { level: string; study: string; trial: string; scenario: string; condition: string; warmup: boolean; assets: string[] }
export interface RecordBase { type: string }
export interface Frame extends RecordBase {
  ts_ns?: number; started_ns?: number; ticks_per_second?: number; pid?: number; tid?: number; tgid?: number
  process_start_ticks?: number; task_start_ticks?: number; task_start_ns?: number; sample_index?: number
  cpu_ticks?: number; rss_bytes?: number | null; runnable_wait_ns?: number | null; voluntary_switches?: number | null
  involuntary_switches?: number | null; thread_count?: number | null; read_bytes?: number | null; write_bytes?: number | null
  comm?: string; state?: string; scope?: string; event?: string; family?: string; duration_ns?: number; category?: string
  operation?: string; direction?: string; srtt_ns?: number | null; syscall?: number; errno?: number; cpu?: number
  block_status?: number; socket_retransmits_total?: number | null; reason?: string
}
export interface Histogram {
  count: number; total_ns: number; p95: { estimate_ns: number; lower_ns: number; upper_ns: number }
  buckets: [number, number, number][]
}
export interface Entity {
  tgid: number; tid: number | null; process_start_ticks: number; task_start_ticks: number | null; task_start_ns?: number | null
  procfs: { peak_sampled_rss_bytes: number | null; counters: Record<string, { delta: number; covered_ns: number }> } | null
  scheduler: { runnable_wait: Histogram | null; on_cpu: Histogram | null } | null
  syscalls: { observed_completions: number; latency: Histogram } | null
  block: { service_latency: Histogram | null; completions: number } | null
  original_bio?: { submit_to_completion_latency: Histogram }
  tcp: { observations: number; srtt: Histogram | null } | null
}
export interface WindowRecord extends RecordBase { type: 'window'; index: number; start_ns: number; end_ns_exclusive: number; entities: Entity[]; quality: Record<string, number> }
export interface CoverageFamily { active: boolean | null; state: string; accepted: number; coverage: string | null; loss: { ring_drops: number | null; state_failures: number | null; unpaired_exits: number | null; emitted: number | null; received: number | null } | null }
export interface SourceQuality { source: string; ended: boolean; status: string; diagnostics: Record<string, number>; families: Record<string, CoverageFamily> }
export interface AggregateMeta extends RecordBase { origin_monotonic_ns: number; inputs: { source: string; ticks_per_second: number }[]; kernel_event_order?: string }
export interface AggregateEnd extends RecordBase { inputs: SourceQuality[]; source_overlap_ns: number | null; window_diagnostics: Record<string, number> }
export interface Metrics { metadata: AggregateMeta; quality: AggregateEnd; windows: WindowRecord[]; total_windows: number }
export interface Node { id: string; kind: string; value?: number; label?: string; text?: string; unit?: string; family?: string }
export interface Graph { nodes: Node[]; edges: { source: string; target: string; relation: string }[] }
export interface Cause { cause: string; rank: number; tier: string; supporting: string[]; contradictory: string[]; missing: string[]; quality_issues: string[]; investigate: string; alternative: string; node: string }
export interface Diagnosis extends RecordBase {
  type: 'process_diagnosis'; process: { tgid: number; process_start_ticks: number }
  window: { index: number; start_monotonic_ns: number; end_monotonic_ns_exclusive: number; sources: string[] }
  status: string; ranked_causes: { cause: string; rank_key: number[]; strongest_cases: number[] }[]
  cases: { thread: { tid: number } | null; symptoms: string[]; graph: Graph; ranked_causes: Cause[] }[]
}
export interface Finding extends RecordBase {
  type: 'finding'; category: string; process: { tgid: number }; window: { index: number }; observation_seconds: number
  severity: { level: string; ratio: number }; evidence_quality: { grade: string; coverage_issues: string[] }
  measurements: { name: string; value: number; unit: string; source: string }[]
  investigation: string; limitations: string[]; missing_evidence: string[]; contradictory_evidence: string[]
}
export interface Summary {
  counts: Record<'true_positive' | 'true_negative' | 'false_positive' | 'false_negative' | 'inconclusive', number>
  total: number; qualified: number; coverage: number | null; precision: number | null
  recall_among_qualified: number | null; correctness_among_qualified: number | null
}
export interface DiagnosticReport {
  provenance: { kind: string; run?: string }; reported_case_metrics: Summary | null
  matrices: Record<string, { status: string; metrics: Summary | null; studies?: { status: string; scenario?: string; metrics?: Summary }[] }>
}
export interface Distribution { n: number; median: number | null; min: number | null; max: number | null; mad: number | null }
export interface Comparison {
  comparable_settings: boolean; limitations?: string[]; incompatibilities?: string[]; warnings?: string[]
  application_result?: string; primary?: string
  inference?: { method?: string; status: string; p_value?: number; pairs?: number; median_change_interval_95?: number[] }
  metric_changes: { metric: string; unit?: string; baseline: number | Distribution; current: number | Distribution; difference: number | null; percent_change: number | null; direction?: string }[]
  finding_changes?: { name: string; change: string; observed_runs?: number[]; total_runs?: number[] }[]
  ranked_explanation_changes?: Record<string, unknown>[]
}
export const sessionUrl = (id: string) => `/api/sessions/${encodeURIComponent(id)}`
export const runUrl = (r: Run) => `/api/runs/${r.environment}/${encodeURIComponent(r.run)}`
export const trialUrl = (r: Run, t: Trial) => `${runUrl(r)}/trials/${t.level}/${t.study}/${t.trial}`
export const isActive = (s?: Session | null) => s?.status === 'running' || s?.status === 'stopping'

async function checked(path: string, init?: RequestInit): Promise<Response> {
  const result = await fetch(path, init)
  if (!result.ok) {
    const payload = await result.json().catch(() => null)
    const details = typeof payload?.detail === 'string' ? payload.detail : Array.isArray(payload?.detail)
      ? payload.detail.map((e: { msg: string }) => e.msg).join(' · ') : result.statusText
    throw new Error(`${result.status} · ${details || 'Request failed'}`)
  }
  return result
}
export async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  return (await checked(path, { signal })).json()
}
let analysisTail: Promise<unknown> = Promise.resolve()
export function analysisGet<T>(path: string, signal?: AbortSignal): Promise<T> {
  const result = analysisTail.then(() => { signal?.throwIfAborted(); return get<T>(path, signal) })
  analysisTail = result.catch(() => {})
  return result
}
export async function send<T>(path: string, body?: unknown, method = 'POST'): Promise<T> {
  const json = body !== undefined
  return (await checked(path, { method, ...(json && { body: JSON.stringify(body), headers: { 'Content-Type': 'application/json' } }) })).json()
}
export async function attach(path: string, file: File): Promise<Session> {
  return (await checked(path, { method: 'PUT', body: file, headers: { 'Content-Type': 'application/x-ndjson' } })).json()
}

export async function readLines<T>(path: string, accept: (row: T) => void, signal?: AbortSignal) {
  const response = await checked(path, { signal })
  if (!response.body) throw new Error('Response has no telemetry body')
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending = ''
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      const lines = (pending + value).split('\n')
      pending = lines.pop()!
      for (const line of lines) if (line.trim()) accept(JSON.parse(line))
      if (pending.length > 2_000_000) throw new Error('Telemetry record exceeds the dashboard limit')
    }
    if (pending.trim()) accept(JSON.parse(pending))
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}
export async function readRecords<T>(path: string, signal?: AbortSignal, limit = 5000): Promise<T[]> {
  const rows: T[] = []
  await readLines<T>(path, row => {
    if (rows.length === limit) throw new Error('Report exceeds the dashboard preview limit. Download it to inspect all records.')
    rows.push(row)
  }, signal)
  return rows
}
