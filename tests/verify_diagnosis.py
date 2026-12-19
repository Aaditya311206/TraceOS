"""Replay real WSL2 evidence and compare the compiled CLI's raw and aggregate paths."""
import argparse
import json
from pathlib import Path
import subprocess


def read(path):
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def run(command, path, out, *args):
    with out.open("w", encoding="utf-8") as f:
        subprocess.run([*command, str(path), "--json", *args], stdout=f, check=True)
    rows = read(out)
    assert rows[0]["schema"] == "traceos.diagnosis" and rows[-1]["type"] == "diagnostic_end"
    return rows


def cpu(directory, results, prefix, command):
    for label in ("healthy", "contended"):
        src = directory / (label + "-aggregate.ndjson")
        thresholds = ("--thresholds", str(directory / "live-thresholds.json"))
        rows = run(command, src, results / f"{prefix}-{label}-diagnosis.ndjson", *thresholds)
        raw_path = directory / (label + "-kernel.ndjson")
        raw = run(command, raw_path, results / f"{prefix}-{label}-raw-diagnosis.ndjson",
                  "--window-ms", "5000", *thresholds)
        assert raw == rows, "raw capture and aggregate paths disagree"
        events = [r for r in read(raw_path) if r["type"] == "kernel_event"]
        targets = {(r["tgid"], r["tid"], r["task_start_ns"]) for r in events}
        groups = [r for r in rows if r["type"] == "process_diagnosis"]
        assert len(groups) == 1 and len(targets) == 1
        group, = groups
        case, = group["cases"]
        assert (group["process"]["tgid"], case["thread"]["tid"], case["thread"]["task_start_ns"]) in targets
        nodes = {n["id"]: n for n in case["graph"]["nodes"]}
        waited = sum(r["duration_ns"] for r in events if r["event"] == "runnable")
        assert nodes["scheduler.runnable_elapsed"]["value"] == waited
        ranked = [c["cause"] for c in group["ranked_causes"]]
        if label == "contended":
            assert ranked == ["scheduling_delay"] and group["status"] == "ranked_hypotheses", group
            assert case["ranked_causes"][0]["tier"] == "measured_pattern"
        else:
            assert not ranked and group["status"] == "insufficient_evidence", group
        print(f"{prefix} {label}: {len(events)} attributed kernel events, {waited} ns runnable; "
              f"ranks {ranked}; raw/aggregate agreement.", flush=True)


def saved(inputs, results, command):
    for label in ("procfs", "scheduler", "syscalls", "pressure", "tcp", "block", "joint"):
        src = inputs / f"aggregate-{label}.ndjson"
        rows = run(command, src, results / f"saved-{label}-diagnosis.ndjson")
        assert rows[-1]["status"] == "insufficient_evidence"
        assert rows[0]["coverage"] == read(src)[-1]["inputs"]
        if label == "pressure":
            assert rows[0]["coverage"][0]["families"]["syscalls"]["loss"]["ring_drops"] == 100988
        if label == "joint":
            assert all(len(r["window"]["sources"]) == 1 for r in rows if r["type"] == "process_diagnosis")
        print(f"Saved {label}: insufficient evidence, original capture coverage retained.", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--mode", choices=("cpu", "saved"), required=True)
    parser.add_argument("--command", nargs="+", required=True)
    args = parser.parse_args()
    if args.mode == "saved":
        saved(args.inputs, args.results, args.command)
    else:
        cpu(args.inputs, args.results, args.inputs.name, args.command)


if __name__ == "__main__":
    main()

