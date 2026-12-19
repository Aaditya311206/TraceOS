"""Attribute completed telemetry intervals within an independently timed application phase."""
import argparse
from causal import GUIDANCE
from bisect import bisect_right
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sys

from detect import load_object, rows, settings
from run_metrics import app_metrics

NS = 10**9
MAX_EVENTS = 1_000_000


def percentile(values, minimum):
    if len(values)<minimum:
        return None
    return sorted(values)[math.ceil(.95*len(values))-1]


def enclosed(intervals, start, end):
    """Disjoint, sorted intervals: positive intersections and their total duration."""
    i = max(0,bisect_right(intervals,(start,math.inf))-1)
    count = elapsed = 0
    while i<len(intervals) and intervals[i][0]<end:
        lo,hi = intervals[i]
        overlap = min(hi,end)-max(lo,start)
        if overlap>0:
            elapsed += overlap
            count += 1
        i += 1
    return count,elapsed


def analyze_thread(events, duration, minimum):
    on, waits, wakes, calls, service, rtts = [], [], set(), [], [], []
    wake_runs=[]
    tcp_max=None
    for ts,delta,kind,detail,category,err,srtt,retrans in events:
        lo=ts-delta
        if kind=="on_cpu":
            on.append((lo,ts))
        elif kind=="runnable":
            waits.append(delta)
            if detail==1:
                wake_runs.append((lo,ts))
        elif kind=="wake":
            wakes.add(ts)
        elif kind=="syscall":
            calls.append((lo,ts,detail,category,err))
        elif kind=="block_complete":
            service.append((lo,ts))
        elif kind=="tcp_activity":
            if srtt is not None:
                rtts.append(srtt)
            if retrans is not None:
                tcp_max=max(tcp_max or 0,retrans)
    on.sort()
    off=[hi for _,hi in on]
    blocked=[]
    # A switch-out followed by the wake that actually began the next dispatch's runnable interval.
    for wake,dispatch in sorted(set(wake_runs)):
        if wake not in wakes:
            continue
        i=bisect_right(off,wake)-1
        if i>=0 and i+1<len(on) and off[i]<wake<=dispatch and dispatch==on[i+1][0] and (not blocked or off[i]>=blocked[-1][1]):
            blocked.append((off[i],wake))
    service.sort()
    numbers=defaultdict(lambda:[0,0])
    categories=defaultdict(lambda:[0,0])
    futex=[]
    matched_calls=matched_requests=matched_service=io_blocked=futex_blocked=0
    for lo,hi,number,category,err in calls:
        ns=hi-lo
        for acc in (numbers[number],categories[category]):
            acc[0]+=1
            acc[1]+=ns
        if category=="futex":
            futex.append(ns)
            futex_blocked+=enclosed(blocked,lo,hi)[1]
        if category=="file_api" and not err:
            # Only whole, successful, attributable guest requests nested in the same thread's call.
            i=bisect_right(service,(lo,-1))
            found=0
            last_end=lo
            while i<len(service) and service[i][0]<hi:
                a,b=service[i]
                if b<=hi:
                    found+=1
                    begin=max(a,last_end)
                    if begin<b:
                        matched_service+=b-begin
                        io_blocked+=enclosed(blocked,begin,b)[1]
                        last_end=b
                i+=1
            matched_calls+=bool(found)
            matched_requests+=found
    return dict(runnable_count=len(waits),runnable_ns=sum(waits),runnable_p95_ns=percentile(waits,minimum),
                on_cpu_ns=sum(b-a for a,b in on),blocked_observed_ns=sum(b-a for a,b in blocked),
                futex_count=len(futex),futex_ns=sum(futex),futex_p95_ns=percentile(futex,minimum),
                futex_blocked_overlap_ns=futex_blocked,file_calls_with_service=matched_calls,
                nested_block_requests=matched_requests,nested_service_ns=matched_service,
                nested_service_blocked_ns=io_blocked,block_count=len(service),
                block_p95_ns=percentile([b-a for a,b in service],minimum),
                socket_calls=categories.get("socket_api",[0,0])[0],socket_ns=categories.get("socket_api",[0,0])[1],
                tcp_srtt_samples=len(rtts),tcp_srtt_p95_ns=percentile(rtts,minimum),
                tcp_cumulative_max=tcp_max,calls_by_number=dict(numbers),calls_by_category=dict(categories))


def phase_quality(info, source, lo, capture_start, last, actual):
    loss=info.get("loss") or {}
    issues=[]
    if not info.get("active") or not source.get("ended"):
        issues.append("inactive or incomplete source")
    if (any(type(loss.get(k)) is not int or loss[k]<0 for k in
            ("ring_drops","state_failures","emitted","received","unpaired_exits"))
            or loss.get("ring_drops") or loss.get("state_failures")
            or loss.get("emitted")!=actual or loss.get("received")!=actual or info.get("accepted")!=actual):
        issues.append("missing counts, dropped records or state failure")
    outside=False
    if loss.get("unpaired_exits"):
        outside=type(last) is int and last>0 and capture_start<=last<lo
        if not outside:
            issues.append("unpaired exits with unknown or overlapping timing")
    for k,v in source["diagnostics"].items():
        if v and not k.endswith("_events") and k!="reorder_capacity_flush":
            issues.append(k)
    return dict(issues=issues,loss=loss,last_unpaired_exit_ns=last,
                all_unpaired_before_phase=outside,reorder_capacity_flush=source["diagnostics"].get("reorder_capacity_flush",0))


def extract(kernel, aggregate, app, protocol):
    cfg=settings()
    with open(aggregate,"rb") as f:
        records=rows(f)
        meta=next(records)
        if (meta.get("schema"),meta.get("version"),meta.get("aligned_captures"))!=("traceos.aggregate",1,True):
            raise ValueError("phase analysis requires a clock-aligned version 1 aggregate")
        footer={}
        flags=Counter()
        for r in records:
            if r["type"]=="aggregate_end":
                footer=r
            if r["type"]=="window" and max(meta["origin_monotonic_ns"]+r["start_ns"],app["start_ns"])<min(
                    meta["origin_monotonic_ns"]+r["end_ns_exclusive"],app["end_ns"]):
                flags.update(r["quality"])
    starts={s["source"]:s for s in meta["inputs"]}
    ends={s["source"]:s for s in footer["inputs"]}
    spans={k:(s["starts_at_ns"],ends[k]["end_ns"]) for k,s in starts.items()}
    target={k:app[k] for k in ("tgid","process_start_ticks")}
    if (set(starts)!={"procfs","ebpf"} or starts["procfs"].get("workload")!=protocol["workload"]
            or not all(v["ended"] for v in ends.values())):
        raise ValueError("missing workload or source coverage")
    _,covered=app_metrics(app,target,protocol["workload"],meta["inputs"],spans,cfg["minimum_latency_samples"])
    if not covered:
        raise ValueError("timed application phase extends beyond shared coverage")
    lo,hi=app["start_ns"],app["end_ns"]
    selected=False
    events=defaultdict(list)
    counts=Counter()
    last=None
    raw_loss={}
    with open(kernel,"rb") as f:
        records=rows(f)
        header=next(records)
        if (header.get("type")!="kernel_meta" or header.get("clock")!="CLOCK_MONOTONIC" or header.get("filter")!="tgid"
                or header.get("started_ns")!=spans["ebpf"][0]
                or any(header.get(k)!=app[k] for k in ("boot_id","pid_namespace_inode"))):
            raise ValueError("kernel clock or scope mismatch")
        for r in records:
            t=r["type"]
            if t=="kernel_target":
                if selected or any(r[k]!=v for k,v in target.items()):
                    raise ValueError("requires one matching target generation")
                selected=True
            elif t=="kernel_event":
                if not selected or r["tgid"]!=target["tgid"] or r["task_start_ns"]<=0:
                    raise ValueError("unattributed event")
                counts[r["family"]]+=1
                if sum(counts.values())>MAX_EVENTS:
                    raise ValueError("phase input exceeds event budget")
                ts,delta=r["ts_ns"],r["duration_ns"]
                if type(ts) is not int or type(delta) is not int or delta<0 or ts<0:
                    raise ValueError("invalid event time")
                kind=r["event"]
                # SRTT is a sample, not an interval ending at this timestamp.
                if not lo<=ts<hi or (kind!="tcp_activity" and ts-delta<lo):
                    continue
                if kind=="block_complete" and (r.get("attribution")!="single_bio_submitter" or r.get("block_status")!=0):
                    continue
                events[r["tid"],r["task_start_ns"]].append((ts,delta,kind,r["detail"],r.get("category"),
                        r.get("errno"),r.get("srtt_ns"),r.get("socket_retransmits_total")))
            elif t=="kernel_loss":
                if r["family"] in raw_loss:
                    raise ValueError("duplicate kernel loss trailer")
                raw_loss[r["family"]]=r
                if r["family"]=="syscalls":
                    last=r.get("last_unpaired_exit_ns")
            elif t=="kernel_end" and (r["ts_ns"]!=spans["ebpf"][1] or r.get("error")!=0):
                raise ValueError("inconsistent capture boundaries")
        if not selected or r["type"]!="kernel_end":
            raise ValueError("incomplete kernel capture")
    q={}
    for fam,info in ends["ebpf"]["families"].items():
        if info.get("active") and any(raw_loss.get(fam,{}).get(k)!=v for k,v in (info.get("loss") or {}).items()):
            raise ValueError("aggregate loss summary differs from raw capture")
        q[fam]=phase_quality(info,ends["ebpf"],lo,spans["ebpf"][0],last if fam=="syscalls" else None,counts[fam])
        if any(flags[k] for k in ("same_tick_identity_collision","entity_observations_omitted","identity_state_evictions")):
            q[fam]["issues"].append("ambiguous or incomplete entity coverage")
    duration=hi-lo
    threads=[]
    numbers=defaultdict(lambda:[0,0])
    for (tid,birth),ev in sorted(events.items()):
        v=analyze_thread(ev,duration,cfg["minimum_latency_samples"])
        for n,(count,ns) in v["calls_by_number"].items():
            numbers[str(n)][0]+=count
            numbers[str(n)][1]+=ns
        threads.append(dict(tid=tid,start_ns=birth,**v))
    n=app["completed"]
    lat=app["request_latencies_ns"]
    if n!=len(lat) or n+app["failed"]!=app["attempted"] or app["attempted"]+app["missed_slots"]!=app["offered"]:
        raise ValueError("application accounting mismatch")
    count=sum(v[0] for v in numbers.values())
    elapsed=sum(v[1] for v in numbers.values())
    return dict(schema="traceos.phase",version=1,protocol=protocol,target=target,boot_id=app["boot_id"],
                phase_ns=[lo,hi],duration_ns=duration,threads=threads,quality=q,window_flags=dict(flags),
                application={**{k:app[k] for k in ("offered","attempted","completed","failed","missed_slots")},
                             "operations_s":n*NS/duration,"mean_ns":sum(lat)/n if n else None,
                             "p95_ns":percentile(lat,cfg["minimum_latency_samples"])},
                client_observations={k:app.get(k) for k in ("deadline_failures","other_failures","failed_elapsed_ns","peer_ack_count","peer_ack_delay_ns")},
                numbers=dict(numbers),syscalls_s=count*NS/duration,syscalls_per_completed=count/n if n else None,
                syscall_elapsed_ns_per_completed=elapsed/n if n else None)


def interpret(run, baseline):
    """Independent reference and process-level phase evidence. No experiment labels are inputs."""
    if baseline.get("schema")!="traceos.phase" or baseline.get("version")!=1:
        raise ValueError("expected a version 1 phase reference")
    if run["protocol"]!=baseline["protocol"] or (run["boot_id"],run["target"])==(baseline["boot_id"],baseline["target"]):
        raise ValueError("incompatible or reused reference")
    cfg=settings()
    a,b=run["application"],baseline["application"]
    enough=b["completed"]>=cfg["minimum_workload_events"] and b["failed"]==0
    throughput=bool(enough and b["operations_s"] and a["operations_s"]<=b["operations_s"]*(1-cfg["throughput_loss_fraction"]))
    latency=bool(enough and b["p95_ns"] and a["p95_ns"] is not None and a["p95_ns"]>=1.20*b["p95_ns"])
    impacted=throughput or latency
    dur=run["duration_ns"]
    candidates={}
    def consider(name, families, gate, witness, measurements):
        if not gate or not impacted:
            return
        limits=sorted({f"{side} {f}: {issue}" for side,data in (("current",run),("reference",baseline))
                       for f in families for issue in data["quality"][f]["issues"]})
        item=dict(cause=name,tid=witness,domains=families,issues=limits,measurements=measurements)
        candidates.setdefault(name,[]).append(item)
    def per_op(row,field):
        n=row["application"]["completed"]
        return sum(t[field] for t in row["threads"])/n if n else None
    ref_wait=max((t["runnable_ns"]/baseline["duration_ns"] for t in baseline["threads"]),default=0)
    futex_growth=(per_op(run,"futex_blocked_overlap_ns") or 0)>(per_op(baseline,"futex_blocked_overlap_ns") or 0)
    storage_growth=(per_op(run,"nested_service_ns") or 0)>(per_op(baseline,"nested_service_ns") or 0)
    for t in run["threads"]:
        who=[t["tid"],t["start_ns"]]
        wait=t["runnable_ns"]
        consider("scheduling_delay",["scheduler"],t["runnable_count"]>=cfg["minimum_latency_samples"] and
                 wait>dur/2 and wait/dur>ref_wait and wait>t["on_cpu_ns"],who,
                 {k:t[k] for k in ("runnable_count","runnable_ns","on_cpu_ns","runnable_p95_ns")})
        consider("synchronization_wait",["scheduler","syscalls"],(t["futex_p95_ns"] or 0)>=cfg["futex_p95_ms"]*1e6
                 and futex_growth and t["futex_ns"]/dur>=cfg["futex_wall"] and t["futex_blocked_overlap_ns"]>t["futex_ns"]/2,who,
                 {k:t[k] for k in ("futex_count","futex_p95_ns","futex_ns","futex_blocked_overlap_ns")})
        file_ns=t["calls_by_category"].get("file_api",[0,0])[1]
        consider("storage_wait",["scheduler","syscalls","block"],t["file_calls_with_service"]>=cfg["minimum_latency_samples"]
                 and storage_growth and file_ns/dur>=cfg["file_api_wall"] and t["nested_service_ns"]>file_ns/2
                 and t["nested_service_blocked_ns"]>t["nested_service_ns"]/2,who,
                 {k:t[k] for k in ("file_calls_with_service","nested_block_requests","nested_service_ns",
                                    "nested_service_blocked_ns","block_p95_ns")})
    for n,(count,elapsed) in run["numbers"].items():
        if not a["completed"] or not b["completed"] or a["failed"] or b["failed"]:
            continue
        old_count,old_ns=baseline["numbers"].get(n,[0,0])
        excess=elapsed/a["completed"]-old_ns/b["completed"]
        increase=a["mean_ns"]-b["mean_ns"]
        consider("kernel_interaction",["syscalls"],not baseline["quality"]["syscalls"]["issues"]
                 and count*NS/dur>=cfg["syscalls_per_s"] and elapsed/dur>=cfg["syscall_busy_wall"]
                 and count/a["completed"]>old_count/b["completed"] and increase>0 and excess>=increase/2,None,
                 dict(number=n,count=count,elapsed_ns=elapsed,extra_elapsed_ns_per_completed=excess))
    # Peer protocol pacing has an application-side clock observation distinct from transport RTT.
    ack=run["client_observations"]
    prev=baseline["client_observations"]
    counts=[t["tcp_srtt_samples"] for t in run["threads"]]
    max_rtt=max((t["tcp_srtt_p95_ns"] or 0 for t in run["threads"]),default=0)
    if (a["completed"] and b["completed"] and not a["failed"] and not b["failed"] and
            ack["peer_ack_delay_ns"] is not None and prev["peer_ack_delay_ns"] is not None
            and (ack["peer_ack_count"] or 0)>=cfg["minimum_latency_samples"]):
        extra=ack["peer_ack_delay_ns"]/a["completed"]-prev["peer_ack_delay_ns"]/b["completed"]
        change=a["mean_ns"]-b["mean_ns"]
        consider("peer_response_wait",["tcp"],sum(counts)>=cfg["minimum_latency_samples"] and change>0
                 and extra>=change/2,None,dict(extra_measured_peer_pause_ns_per_completed=extra,
                                          max_thread_srtt_p95_ns=max_rtt or None,peer_ack_count=ack["peer_ack_count"]))
    ranks=[]
    for name,witnesses in candidates.items():
        clean=any(not w["issues"] for w in witnesses)
        alternative, investigation=GUIDANCE.get(name,("Client or guest scheduling can prolong the peer pause.",
                                                      "Compare client acknowledgement timing with connection-level spans."))
        ranks.append(dict(cause=name,quality="measured_association" if clean else "limited",
                          sources=witnesses[0]["domains"],alternative=alternative,investigate=investigation))
    ranks.sort(key=lambda row:(row["quality"]=="limited",-len(row["sources"]),row["cause"]))
    return dict(ranked_causes=ranks,throughput_degraded=throughput,latency_degraded=latency,reference_application=b,
                candidates=candidates,limits=["Application outcome is process-wide; no request-to-thread mapping.",
                "A switch-out to matched wake gives an observed non-runnable interval, without a wait-site identity.",
                "Socket time can include peer or application waiting; cumulative TCP snapshots do not give a retransmission delta."])


def main():
    p=argparse.ArgumentParser()
    for k in ("kernel","aggregate","application","protocol"):
        p.add_argument("--"+k,required=True)
    p.add_argument("--reference",help="independent traceos.phase JSON for the same workload configuration")
    args=p.parse_args()
    result=extract(args.kernel,args.aggregate,load_object(args.application),load_object(args.protocol))
    if args.reference:
        result["interpretation"]=interpret(result,load_object(args.reference))
    print(json.dumps(result,allow_nan=False))
    return 0


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError, StopIteration) as exc:
        sys.exit(f"traceos diagnose-phase: {exc}")
