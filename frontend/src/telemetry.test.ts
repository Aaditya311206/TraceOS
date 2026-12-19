import { describe, expect, it } from 'vitest'
import { boundedAppend, sampledPoints, sumKnown, windowPoints, NS } from './telemetry'
import { interval } from './investigation'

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

  it('bounds the live tail and treats TCP observations as points', () => {
    expect(boundedAppend([1,2],[3,4],3)).toEqual([2,3,4])
    expect(interval({type:'kernel_event',event:'tcp_activity',ts_ns:2*NS,duration_ns:NS},0)).toEqual([2,2])
    expect(interval({type:'kernel_event',event:'on_cpu',ts_ns:2*NS,duration_ns:NS},0)).toEqual([1,2])
  })
})
