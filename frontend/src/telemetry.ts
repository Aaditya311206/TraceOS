import { useEffect, useState } from 'react'
import { type Entity, type Frame, type Metrics, type Session, type WindowRecord, isActive, readLines, sessionUrl } from './api'

export const NS = 1_000_000_000
export const MIB = 1024 ** 2
export const title = (s: string) => s.replace(/_/g, ' ').replace(/\b(cpu|rss|tcp|tid|pid|io)\b/gi, c => c.toUpperCase()).replace(/^[a-z]/, c => c.toUpperCase())
export const number = (value?: number | null, digits = 1) => value == null || !Number.isFinite(value) ? '—' :
  new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(value)
export const percent = (value?: number | null, digits = 1) => value == null ? '—' : `${number(value, digits)}%`
export const millis = (ns?: number | null) => ns == null ? '—' : `${number(ns / 1e6, 3)} ms`
export const mib = (b?: number | null) => b == null ? '—' : `${number(b / MIB)} MiB`
export const date = (seconds: number) => new Date(seconds * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
export const last = <T>(items: T[]) => items.at(-1)
/** Most recent observed value. Sources can end at different times, so the final point may lack it. */
export const latest = (points: Point[], key: Exclude<keyof Point, 't'>) => points.findLast(p => p[key] != null)?.[key]
export const sumKnown = (items: (number | null | undefined)[]) =>
  items.length && items.every(item => item != null) ? items.reduce<number>((a, b) => a + b!, 0) : null
export const boundedAppend = <T>(old: T[], next: T[], cap: number): T[] => [...old, ...next].slice(-cap)

export interface Point { t: number; cpu: number | null; rss: number | null; wait: number | null; switches: number | null }
export function sampledPoints(frames: Frame[], hz?: number, origin?: number): Point[] {
  if (!hz || origin == null) return []
  const previous = new Map<string, Frame>()
  const rounds = new Map<number, { ts: number; cpu: (number | null)[]; rss: (number | null | undefined)[]; wait: (number | null)[]; switches: (number | null)[]; threadWait: (number | null)[]; threadSwitches: (number | null)[] }>()
  for (const frame of frames) {
    if (frame.type !== 'sample' || frame.ts_ns == null || frame.sample_index == null) continue
    const key = `${frame.pid}/${frame.process_start_ticks}/${frame.tid ?? 0}/${frame.task_start_ticks ?? 0}`
    const old = previous.get(key)
    const round = rounds.get(frame.sample_index) ?? { ts: frame.ts_ns, cpu: [], rss: [], wait: [], switches: [], threadWait: [], threadSwitches: [] }
    const delta = (field: 'cpu_ticks' | 'runnable_wait_ns' | 'voluntary_switches' | 'involuntary_switches') => {
      const a = frame[field], b = old?.[field]
      return a != null && b != null && a >= b ? a - b : null
    }
    const dt = old?.ts_ns == null ? null : (frame.ts_ns - old.ts_ns) / NS
    const cpu = delta('cpu_ticks'), wait = delta('runnable_wait_ns')
    const switches = sumKnown([delta('voluntary_switches'), delta('involuntary_switches')])
    if (frame.scope === 'process') {
      round.cpu.push(cpu != null && dt && dt > 0 ? cpu / hz / dt * 100 : null)
      round.rss.push(frame.rss_bytes)
      round.wait.push(wait == null ? null : wait / 1e6)
      round.switches.push(switches)
    } else if (frame.scope === 'thread') {
      round.threadWait.push(wait == null ? null : wait / 1e6)
      round.threadSwitches.push(switches)
    }
    rounds.set(frame.sample_index, round)
    previous.set(key, frame)
  }
  return [...rounds.values()].map(r => ({ t: (r.ts-origin)/NS, cpu: sumKnown(r.cpu),
    rss: sumKnown(r.rss), wait: sumKnown(r.wait) ?? sumKnown(r.threadWait), switches: sumKnown(r.switches) ?? sumKnown(r.threadSwitches) }))
}
/** Procfs counts switches and runnable time per thread. For a process row, add up its observed threads. */
export function counterDelta(window?: WindowRecord, row?: Entity, name = ''): number | null {
  const own = row?.procfs?.counters[name]?.delta
  if (own != null || !window || !row || row.tid != null) return own ?? null
  const threads = window.entities
    .filter(t => t.tid != null && t.tgid === row.tgid && t.process_start_ticks === row.process_start_ticks)
    .flatMap(t => t.procfs?.counters[name]?.delta ?? [])
  return threads.length ? sumKnown(threads) : null
}
export const runnableWait = (window?: WindowRecord, row?: Entity) =>
  row?.scheduler?.runnable_wait?.total_ns ?? counterDelta(window, row, 'runnable_wait_ns')
export function windowPoints(metrics: Metrics, pid?: number): Point[] {
  const hz = metrics.metadata.inputs.find(s => s.source === 'procfs')?.ticks_per_second
  return metrics.windows.map(w => {
    const rows = w.entities.filter(x => x.tid == null && (pid == null || x.tgid === pid))
    return { t: (w.start_ns + w.end_ns_exclusive) / 2 / NS,
      cpu: sumKnown(rows.map(x => {
        const ticks = x.procfs?.counters.cpu_ticks
        return ticks?.covered_ns && hz ? 100 * ticks.delta * NS / ticks.covered_ns / hz : null
      })),
      rss: sumKnown(rows.map(x => x.procfs?.peak_sampled_rss_bytes)),
      wait: sumKnown(rows.map(x => { const ns = runnableWait(w, x); return ns == null ? null : ns / 1e6 })),
      switches: sumKnown(rows.map(x => sumKnown([counterDelta(w, x, 'voluntary_switches'), counterDelta(w, x, 'involuntary_switches')]))) }
  })
}
export const processWindows = (windows: WindowRecord[]) => windows.flatMap(w => w.entities.filter(e => e.tid == null))

interface Live { id?: string; state: string; frames: Frame[]; meta: Frame | null; end: Session | null }
const emptyLive: Live = { state: 'Idle', frames: [], meta: null, end: null }

export function useLive(session?: Session) {
  const [live, setLive] = useState(emptyLive)
  const active = isActive(session)
  const id = session?.id
  useEffect(() => {
    if (!id || !active) return
    setLive({ ...emptyLive, id, state: 'Connecting' })
    let stream: EventSource | undefined, retry: number | undefined
    let cursor = 0, pending: Frame[] = [], timer: number | undefined, delay = 1000
    const flush = () => {
      const batch = pending
      pending = []
      if (timer !== undefined) window.clearTimeout(timer)
      timer = undefined
      setLive(prev => ({ ...prev, frames: boundedAppend(prev.frames, batch, 6000) }))
    }
    const connect = () => {
      const connection = new EventSource(`${sessionUrl(id)}/stream?cursor=${cursor}`)
      stream = connection
      connection.onopen = () => {
        delay = 1000
        setLive(prev => ({ ...prev, state: 'Streaming' }))
      }
      connection.onerror = () => {
        setLive(prev => ({ ...prev, state: 'Reconnecting' }))
        if (connection.readyState === EventSource.CLOSED) {
          retry = window.setTimeout(connect, delay)
          delay = Math.min(delay * 2, 8000)
        }
      }
      connection.addEventListener('telemetry', event => {
        const position = Number(event.lastEventId)
        if (!Number.isSafeInteger(position) || position <= cursor) return
        cursor = position
        const row: Frame = JSON.parse(event.data)
        if (row.type === 'meta') setLive(prev => ({ ...prev, meta: row }))
        else {
          pending.push(row)
          if (pending.length >= 500) flush()
          else timer ??= window.setTimeout(flush, 150)
        }
      })
      connection.addEventListener('status', event => {
        flush()
        connection.close()
        setLive(prev => ({ ...prev, end: JSON.parse(event.data), state: 'Capture ended' }))
      })
      connection.addEventListener('unavailable', () => {
        connection.close()
        setLive(prev => ({ ...prev, state: 'Stream limit reached' }))
      })
    }
    connect()
    return () => { stream?.close(); window.clearTimeout(timer); window.clearTimeout(retry) }
  }, [id, active])
  return id && live.id === id ? live : emptyLive
}

export interface EventSlice { start: number; end: number; count: number; events: Frame[] }
export async function kernelSlice(path: string, from: number | null, to: number | null, family: string, tid: number | null, signal: AbortSignal): Promise<EventSlice> {
  let start = 0, end = 0, count = 0
  const kept: Frame[] = []
  await readLines<Frame>(path, row => {
    if (row.type === 'kernel_meta') start = row.started_ns ?? 0
    if (row.type === 'kernel_end') end = row.ts_ns ?? 0
    if (row.type !== 'kernel_event' || row.ts_ns == null) return
    end = Math.max(end, row.ts_ns)
    const t = (row.ts_ns - start) / NS
    if ((from != null && t < from) || (to != null && t > to) || (family !== 'all' && row.family !== family) || (tid != null && tid !== row.tid)) return
    count++
    if (kept.length < 5000) kept.push(row)
    else {
      // Deterministic reservoir over file order. Re-filtering reads the raw capture again.
      const slot = ((Math.imul(count, 2654435761) >>> 0) / 2**32 * count) | 0
      if (slot >= 0 && slot < kept.length) kept[slot] = row
    }
  }, signal)
  return { start, end, count, events: kept.sort((a, b) => a.ts_ns! - b.ts_ns!) }
}
