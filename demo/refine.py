"""Replay blind phase evidence, then score it against the separately stored assignments."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"analysis"))
from phase import extract, interpret, NS
from assess import TRUTH, assess
from scoring import scores
from experiment import aggregate_trial, run_to, rows


def read(p):
    return json.loads(p.read_text(encoding="utf-8"))


def write(p,value):
    with p.open("x",encoding="utf-8") as f:
        json.dump(value,f,indent=2,allow_nan=False)
        f.write("\n")


def features(run):
    threads=run["threads"]
    app=run["application"]
    maximum=lambda key:max((t[key] for t in threads if t[key] is not None),default=None)
    total=lambda key:sum(t[key] for t in threads)
    return dict(completed=app["completed"],attempted=app["attempted"],failed=app["failed"],missed=app["missed_slots"],
                throughput=app["operations_s"],request_p95_ns=app["p95_ns"],calls_s=run["syscalls_s"],
                calls_per_completed=run["syscalls_per_completed"],syscall_ns_per_completed=run["syscall_elapsed_ns_per_completed"],
                futex=total("futex_count"),futex_ms=total("futex_ns")/1e6,
                futex_blocked_ms=total("futex_blocked_overlap_ns")/1e6,block=total("block_count"),
                nested_block=total("nested_block_requests"),service_ms=total("nested_service_ns")/1e6,
                io_blocked_ms=total("nested_service_blocked_ns")/1e6,block_max_thread_p95_ns=maximum("block_p95_ns"),
                max_thread_wait_fraction=maximum("runnable_ns")/run["duration_ns"] if threads else None,
                max_thread_wait_p95_ns=maximum("runnable_p95_ns"),
                socket_ms=total("socket_ns")/1e6,tcp_samples=total("tcp_srtt_samples"),
                tcp_max_thread_p95_ns=maximum("tcp_srtt_p95_ns"),tcp_max_snapshot=maximum("tcp_cumulative_max"))


def observations(folder,app):
    states=Counter()
    tids=set()
    with (folder/"telemetry/process.ndjson").open(encoding="utf-8") as f:
        for line in f:
            r=json.loads(line)
            if (r["type"]=="sample" and r.get("tid") and r["pid"]==app["tgid"] and
                    r["process_start_ticks"]==app["process_start_ticks"] and app["start_ns"]<=r["ts_ns"]<app["end_ns"]):
                states[r["state"]]+=1
                tids.add((r["tid"],r["task_start_ticks"]))
    return dict(thread_states=dict(states),thread_generations_sampled=len(tids))


def rescore(old, run, reference, interpreted, expected, families, positive):
    # Retain all original supported explanations; additional phase witnesses need their own coverage gates.
    supported=list(old["supported_ranking"])
    for name,ws in interpreted["candidates"].items():
        if any(not w["issues"] for w in ws) and name not in supported:
            supported.append(name)
    limitations=list(old["missing_families"])
    for reason in old["coverage_limits"]:
        if reason=="syscalls coverage degraded" and run["quality"]["syscalls"]["all_unpaired_before_phase"] and not run["quality"]["syscalls"]["issues"]:
            continue
        limitations.append(reason)
    for family in families:
        if family in run["quality"]:
            limitations.extend(run["quality"][family]["issues"])
            limitations.extend("reference: "+i for i in reference["quality"][family]["issues"])
    if expected in old["actual_ranking"] and expected not in supported:
        limitations.append("original candidate remained tentative")
    if expected=="network_wait":
        # This study deliberately delays an application peer. Its path-level ground truth is unknown.
        limitations.append("no independently induced or verified TCP path impairment in this peer-delay study")
    if not old["window"]:
        limitations.append("no matching observation window")
    found=expected in supported
    verdict=("true_positive" if found else "false_negative") if positive else ("false_positive" if found else "true_negative")
    return dict(verdict="inconclusive" if limitations else verdict,observed_classification=verdict,
                supported_causes=supported,limitations=sorted(set(limitations)))


def study(folder,out,reaggregate_with=None):
    if not (folder/"A.json").exists():
        return dict(status="no_complete_study",detail=read(folder/"result.json"))
    out.mkdir()
    assignments=[]
    entries=[]
    reference=None
    for cohort in ("A","B"):
        manifest=read(folder/(cohort+".json"))
        for item in manifest["runs"]:
            if cohort != manifest["condition"]:
                raise ValueError("cohort manifest condition mismatch")
            assignments.append((item["id"], item["pair"], item["warmup"], cohort))
            if cohort=="B" and item["warmup"]:
                continue
            trial=folder/item["id"]
            app=read(folder/item["application"])
            protocol={k:manifest[k] for k in ("workload","role","parameters","profile")}
            protocol["environment"]=item["environment"]
            protocol["client_affinity"]=app.get("client_affinity")
            capture = folder/item["capture"]
            if reaggregate_with:
                derived = out/item["id"]
                derived.mkdir()
                capture = derived/"aggregate.ndjson"
                aggregate_trial(reaggregate_with, trial/"telemetry/process.ndjson", trial/"telemetry/events.ndjson", capture)
                run_to(derived/"diagnose.ndjson", [reaggregate_with, "diagnose", capture,
                                                  "--evidence", folder/item["evidence"], "--json"])
            if any(app[k] != v for k,v in item["target"].items()):
                raise ValueError("manifest and application target mismatch")
            run=extract(trial/"telemetry/events.ndjson",capture,app,protocol)
            run["procfs_observations"]=observations(trial,app)
            if item["warmup"]:
                if reference is not None:
                    raise ValueError("expected a single prespecified reference warm-up")
                reference=run
                write(out/"protocol.json",protocol)
                write(out/"reference.json",run)
                continue
            entries.append((trial,item,run,cohort))
    # Sequester assignment and label lookup from feature extraction and inference.
    if reference is None:
        raise ValueError("missing independent reference warm-up")
    predictions=[interpret(run,reference) for _,_,run,_ in entries]
    truth=read(folder/"ground-truth.json")
    expected,families,_=TRUTH[truth["scenario"]]
    schedule=[(s["run"], s["pair"], s["warmup"], s["condition"]) for s in truth["schedule"]]
    if (sorted(assignments) != sorted(schedule) or len({a[0] for a in assignments}) != len(assignments)
            or expected != truth["expected"] or (truth["corrected"],truth["inefficient"]) != ("A","B")):
        raise ValueError("ground truth and cohort assignment disagree")
    results=[]
    for (trial,item,run,cohort),prediction in zip(entries,predictions):
        old=read(trial/"assessment.json")
        if (old["run"],old["pair"],old["warmup"],old["condition"],old["matched_hypothesis"]) != (
                item["id"],item["pair"],False,cohort,expected):
            raise ValueError("archived assessment assignment mismatch")
        archived_window=old["verdict"]
        if reaggregate_with:
            old=assess(truth["scenario"],cohort==truth["inefficient"],item["target"],
                       read(folder/item["application"]),rows(out/item["id"]/"diagnose.ndjson"))
        new=rescore(old,run,reference,prediction,expected,families,cohort==truth["inefficient"])
        run["interpretation"]=prediction
        write(out/(item["id"]+".json"),run)
        client_log=(trial/"application/server.stderr").read_text(encoding="utf-8").strip()
        results.append(dict(id=item["id"],condition=cohort,before=old["verdict"],archived_window_verdict=archived_window,after=new,features=features(run),
                            capture_issues=old["coverage_limits"],quality=run["quality"],procfs=run["procfs_observations"],
                            chosen_window=old["window"],old_ranking=old["actual_ranking"],server_errors=client_log,
                            client=run["client_observations"],client_affinity=run["protocol"]["client_affinity"]))
    # Secondary validation of measured peer pacing has its own denominator.
    peer=[]
    if truth["scenario"]=="network":
        for (_,_,run,cohort),d in zip(entries,predictions):
            if (run["client_observations"]["peer_ack_delay_ns"] is None
                    or reference["client_observations"]["peer_ack_delay_ns"] is None
                    or run["quality"]["tcp"]["issues"] or reference["quality"]["tcp"]["issues"]):
                peer.append("inconclusive")
                continue
            detected=any(not w["issues"] for w in d["candidates"].get("peer_response_wait",[]))
            positive=cohort==truth["inefficient"]
            peer.append(("true_positive" if detected else "false_negative") if positive
                        else ("false_positive" if detected else "true_negative"))
        for r,label in zip(results,peer):
            r["peer_pacing_verdict"]=label
    return dict(peer_pacing=scores(peer) if peer else None,status="complete",scenario=truth["scenario"],before=scores([r["before"] for r in results]),
                after=scores([r["after"]["verdict"] for r in results]),runs=results)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("experiment",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--reaggregate-with",type=Path,help="rebuild windows and diagnoses from saved raw captures with this TraceOS CLI")
    args=p.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    studies=[]
    for folder in sorted(args.experiment.glob("study-*")):
        s=study(folder,args.output/folder.name,args.reaggregate_with)
        studies.append(s)
        print(folder.name,s.get("scenario"),s.get("after",s["status"]),flush=True)
    measured=[r for s in studies for r in s.get("runs",[])]
    if not measured:
        raise ValueError("no measured trials")
    result=dict(studies=studies,before=scores([r["before"] for r in measured]),after=scores([r["after"]["verdict"] for r in measured]))
    write(args.output/"reliability.json",result)
    with (args.output/"summary.txt").open("x",encoding="utf-8") as f:
        for s in studies:
            print(s.get("scenario"),s.get("before"),"->",s.get("after"),file=f)
        print("Total",result["before"],"->",result["after"],file=f)
    print("Total",result["after"])


if __name__=="__main__":
    main()
