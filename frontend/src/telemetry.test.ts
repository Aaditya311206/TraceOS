import { describe, expect, it } from 'vitest'
import type { Diagnosis, Entity, Metrics, WindowRecord } from './api'
import { boundedAppend, counterDelta, latest, sampledPoints, sumKnown, windowPoints, NS } from './telemetry'
import { findDiagnosis, graphLayout, interval, observation } from './investigation'

describe('telemetry presentation', () => {
  it('keeps unavailable values distinct from observed zeros', () => {
    expect(sumKnown([])).toBeNull()
    expect(sumKnown([0, null])).toBeNull()
    expect(sumKnown([0, 0])).toBe(0)
  })

  it('requires consecutive samples of the same process generation', () => {
    const sample = { type:'sample', scope:'process', pid:12, process_start_ticks:10, ts_ns:NS, cpu_ticks:4, sample_index:1 }
    const points = sampledPoints([sample, { ...sample, ts_ns:2*NS, cpu_ticks:29, sample_index:2 },
      { ...sample, process_start_ticks:20, ts_ns:3*NS, cpu_ticks:44, sample_index:3 }], 100, NS)
    expect(points.map(x => x.cpu)).toEqual([null,25,null])
    expect(points.map(x => x.rss)).toEqual([null,null,null])
  })

  it('does not add thread entities to process totals', () => {
    const process = { tgid:12, tid:null, process_start_ticks:3, task_start_ticks:null, scheduler:null, syscalls:null, block:null, tcp:null,
      procfs:{ peak_sampled_rss_bytes:100, counters:{cpu_ticks:{delta:50,covered_ns:NS}} } }
    const points = windowPoints({ metadata:{type:'aggregate_meta',origin_monotonic_ns:0,inputs:[{source:'procfs',ticks_per_second:100}]},
      quality:{type:'aggregate_end',inputs:[],source_overlap_ns:null,window_diagnostics:{}},total_windows:1,
      windows:[{type:'window',index:0,start_ns:0,end_ns_exclusive:NS,quality:{},entities:[process,{...process,tid:13}]}]})
    expect(points[0]).toEqual({t:.5,cpu:50,rss:100,wait:null,switches:null})
  })

  it('adds up per-thread counters that procfs does not report for the process', () => {
    const entity = (tid: number | null, counters: Record<string, number>, start = 3): Entity => ({
      tgid:12, tid, process_start_ticks:start, task_start_ticks:null, scheduler:null, syscalls:null, block:null, tcp:null,
      procfs:{ peak_sampled_rss_bytes:100, counters:Object.fromEntries(Object.entries(counters).map(([k, delta]) => [k, {delta, covered_ns:NS}])) } })
    const window: WindowRecord = { type:'window', index:0, start_ns:0, end_ns_exclusive:NS, quality:{}, entities:[
      entity(null, {cpu_ticks:50}), entity(12, {voluntary_switches:7, involuntary_switches:1, runnable_wait_ns:2e6}),
      entity(13, {voluntary_switches:30, involuntary_switches:2, runnable_wait_ns:3e6}),
      entity(14, {}), entity(15, {voluntary_switches:900}, 4)] }
    const metrics: Metrics = { metadata:{type:'aggregate_meta',origin_monotonic_ns:0,inputs:[{source:'procfs',ticks_per_second:100}]},
      quality:{type:'aggregate_end',inputs:[],source_overlap_ns:null,window_diagnostics:{}}, total_windows:1, windows:[window] }
    expect(windowPoints(metrics)[0]).toEqual({t:.5,cpu:50,rss:100,wait:5,switches:40})
    expect(counterDelta(window, window.entities[2], 'voluntary_switches')).toBe(30)
    expect(counterDelta(window, window.entities[3], 'voluntary_switches')).toBeNull()
  })

  it('reports the latest observed value when a source ends early', () => {
    const points = [{t:1,cpu:5,rss:1,wait:2,switches:3}, {t:2,cpu:6,rss:1,wait:null,switches:null}]
    expect([latest(points,'cpu'), latest(points,'wait'), latest([],'cpu')]).toEqual([6, 2, undefined])
  })

  it('keeps every observation of one process window selectable', () => {
    const row = (sources: string[], causes: number[]) => ({ type:'process_diagnosis', process:{tgid:9,process_start_ticks:1},
      window:{index:1,start_monotonic_ns:0,end_monotonic_ns_exclusive:NS,sources}, status:'', cases:[],
      ranked_causes:causes.map(tier => ({cause:'x',rank_key:[tier],strongest_cases:[0]})) }) as Diagnosis
    const rows = [row(['ebpf'], []), row(['procfs'], [1])]
    expect(new Set(rows.map(observation)).size).toBe(2)
    expect(rows.map(d => findDiagnosis(rows, observation(d)))).toEqual(rows)
    expect(findDiagnosis(rows, '9/1')).toBe(rows[1])
    expect(findDiagnosis(rows, '9/11')).toBeUndefined()
    expect(findDiagnosis(rows, '')).toBe(rows[1])
  })

  it('lays out evidence, causes and symptoms without overlap', () => {
    const nodes = [...['a','b','c'].map(id => ({ id, kind:'measurement' })), { id:'cause', kind:'candidate' },
      { id:'gap', kind:'missing' }, { id:'symptom', kind:'observed_symptom' }]
    const { places, height } = graphLayout(nodes)
    const at = (id: string) => places.get(id)!
    expect(at('a').x).toBeLessThan(at('cause').x)
    expect(at('cause').x).toBeLessThan(at('gap').x)
    expect(at('symptom').x).toBe(at('cause').x)
    expect(at('symptom').y).toBeLessThan(at('cause').y)
    expect(new Set([...places.values()].map(p => `${p.x}/${p.y}`)).size).toBe(nodes.length)
    expect(height).toBeGreaterThan(at('c').y)
    expect(graphLayout([]).places.size).toBe(0)
  })

  it('bounds the live tail and treats TCP observations as points', () => {
    expect(boundedAppend([1,2],[3,4],3)).toEqual([2,3,4])
    expect(interval({type:'kernel_event',event:'tcp_activity',ts_ns:2*NS,duration_ns:NS},0)).toEqual([2,2])
    expect(interval({type:'kernel_event',event:'on_cpu',ts_ns:2*NS,duration_ns:NS},0)).toEqual([1,2])
  })
})
