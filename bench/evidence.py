"""Replay native evidence without writing into the reference tree."""
from collections import Counter
import json
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"analysis"))
from telemetry import Capture
import subprocess as sp

from workloads import ARCHIVE, CLI, read, require, save
from scoring import scores
from verify_phase_batch import verify_order


def losses(stats, observed):
    total = stats["emitted"] + stats["ring_drops"]
    return dict(stats, observed=observed, attempts=total,
                drop_fraction=stats["ring_drops"]/total if total else None,
                delivery_gap=stats["emitted"]-stats["received"],
                file_gap=stats["received"]-observed)


def inventory(path):
    events, targets, pids = Counter(), set(), set()
    counters, hooks = {}, []
    start = end = None
    with path.open() as f:
        for line in f:
            row = json.loads(line)
            match row["type"]:
                case "kernel_meta":
                    start = row["started_ns"]
                case "kernel_end":
                    end = row["ts_ns"]
                    require(not row["error"], "collector error")
                case "kernel_event":
                    events[row["family"]] += 1
                    pids.add(row["tgid"])
                case "kernel_target":
                    targets.add(row["tgid"])
                case "kernel_loss":
                    counters[row["family"]] = row
                case "kernel_probe":
                    if row["attached"]:
                        hooks.append(row)
    require(end and end>start and counters and pids <= targets and events.keys() <= counters.keys(),
            f"invalid capture {path}")
    seconds = (end-start)/1e9
    families = {k:dict(losses(v,events[k]), events_s=events[k]/seconds) for k,v in counters.items()}
    return dict(path=str(path), bytes=path.stat().st_size, seconds=seconds, events=sum(events.values()),
                targets=sorted(targets), observed_pids=sorted(pids), hooks=hooks, families=families)


def diagnostics(base, levels):
    phase, windows, peers, groups = [], [], [], {}
    markers = 0
    for level in levels:
        exp = base/level
        verify_order(exp)
        studies = read(base/(level+"-analysis")/"reliability.json")["studies"]
        require(len(studies)==6, "missing study")
        for index, study in enumerate(studies,1):
            folder = exp/f"study-{index}"
            truth = read(folder/"ground-truth.json")
            require(study["status"]=="complete" and truth["scenario"]==study["scenario"], "study mismatch")
            planned = {r["run"]:r["condition"] for r in truth["schedule"] if not r["warmup"]}
            require(planned=={r["id"]:r["condition"] for r in study["runs"]} and len(planned)==len(study["runs"]),
                    "phase schedule mismatch")
            markers += sum(len(read(folder/(side+".json"))["runs"]) for side in "AB")
            labels = [r["after"]["verdict"] for r in study["runs"]]
            groups[level+"/"+study["scenario"]] = scores(labels)
            phase.extend(labels)
            windows.extend(r["before"] for r in study["runs"])
            peers.extend(r["peer_pacing_verdict"] for r in study["runs"] if "peer_pacing_verdict" in r)
    return dict(phase=scores(phase), by_design=groups, windows=scores(windows),
                peer_pacing=scores(peers), ordered_aggregates=markers)


def time_stage(output, command, inputs, count):
    log = output.with_suffix(".time")
    with output.open("xb") as out:
        sp.run(["/usr/bin/time","-f","%e %M","-o",log,*command], stdout=out, check=True, timeout=100)
    seconds, kib = log.read_text().split()
    return dict(command=list(map(str,command)), seconds=float(seconds), max_rss_kib=int(kib), events=count,
                bytes=sum(p.stat().st_size for p in inputs), inputs=list(map(str,inputs)))


def check_order(path, n):
    # Compare normalized records in arrival order with every yielded record.
    def digest(event):
        return hashlib.sha256(json.dumps(event.wire(0),sort_keys=True).encode()).digest()
    expected = Counter()
    with path.open("rb") as stream:
        raw = Capture(stream,"ebpf",None,250000)
        for row in raw.iter_records:
            event = raw.adapt(row)
            if event:
                expected[digest(event)] += 1
    require(expected.total()==n,"event identity mismatch")
    previous = -1
    with path.open("rb") as stream:
        for event in Capture(stream,"ebpf",None,250000).events():
            require(event.ts_ns >= previous,"nonmonotonic event stream")
            previous = event.ts_ns
            expected[digest(event)] -= 1
    require(not any(expected.values()),"offline event multiset changed")


def replay(root):
    save(root/"replay-code.json", {"sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    reference = diagnostics(ARCHIVE, ["standard","moderate"])
    require(read(ARCHIVE/"fresh-outcomes.json")==reference["phase"], "reference count mismatch")
    save(root/"reference.json",reference)
    saved = {name:inventory(ARCHIVE/(name+".ndjson")) for name in
             ("scheduler","syscalls-tgid","tcp-loopback","block-direct","ring-pressure","representative-loopback")}
    save(root/"archive-loss.json",saved)
    for name,study,run in [("small",2,3),("medium",3,2),("large",4,3)]:
        folder = root/name
        folder.mkdir()
        study_dir = ARCHIVE/f"standard/study-{study}"
        tel = study_dir/f"r{run:03}"/"telemetry"
        p,k,ctx = tel/"process.ndjson",tel/"events.ndjson",tel/"context.json"
        inv = inventory(k)
        save(folder/"raw.json", inv)
        n = inv["events"]
        agg = folder/"aggregate.ndjson"
        times = dict(aggregate=time_stage(agg,[CLI,"aggregate","--procfs",p,"--kernel",k,"--window-ms","1000",
                        "--max-buffered","16384","--offline-kernel-event-limit","250000"], [p,k],n))
        with agg.open() as f:
            require(json.loads(next(f))["kernel_event_order"]=="offline_event_time", "ordering marker")
            footer = json.loads(list(f)[-1])
        src = next(i for i in footer["inputs"] if i["source"]=="ebpf")
        accepted = {k:v["accepted"] for k,v in src["families"].items()}
        require(accepted=={k:v["observed"] for k,v in inv["families"].items()}, "offline event mismatch")
        check_order(k,n)
        save(folder/"accepted.json",accepted)
        for verb in ("detect","diagnose"):
            times[verb] = time_stage(folder/(verb+".ndjson"),[CLI,verb,agg,"--evidence",ctx,"--json"],[agg,ctx],n)
        manifests = [study_dir/(side+".json") for side in "AB"]
        inputs = manifests.copy()
        events = 0
        for path in manifests:
            for r in read(path)["runs"]:
                # The comparator parses warm-ups too, then excludes them from inference.
                inputs.extend(study_dir/r[key] for key in ("capture","application","evidence"))
                with (study_dir/r["capture"]).open() as f:
                    events += sum(v["accepted"] for src in json.loads(list(f)[-1])["inputs"] if src["source"]=="ebpf"
                                  for v in src["families"].values())
        times["compare"] = time_stage(folder/"comparison.json",[CLI,"compare","--series",*manifests,"--json"],inputs,events)
        require(read(folder/"comparison.json")["comparable_settings"], "comparison settings mismatch")
        save(folder/"timing.json",times)


if __name__ == "__main__":
    replay(Path(sys.argv[1]).resolve())
