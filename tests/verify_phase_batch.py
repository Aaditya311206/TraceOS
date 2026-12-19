"""Verify fresh evidence completeness and retain observed outcomes without an accuracy pass threshold."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"demo"))
from scoring import scores


def verify_order(experiment):
    for folder in experiment.glob("study-*"):
        if not (folder/"A.json").exists():
            continue
        for cohort in ("A", "B"):
            manifest = json.loads((folder/f"{cohort}.json").read_bytes())
            for run in manifest["runs"]:
                with (folder/run["capture"]).open() as aggregate:
                    assert json.loads(next(aggregate)).get("kernel_event_order") == "offline_event_time", (
                        f"{folder.name}/{run['id']} did not record offline event ordering")


def main(root, analysis_root=None):
    reports = analysis_root or root
    outcomes=[]
    for level in ("standard","moderate"):
        exp=root/level
        report=json.loads((reports/(level+"-analysis")/"reliability.json").read_text())
        assert len(report["studies"])==6, "incomplete scenario matrix"
        for study,folder in zip(report["studies"],sorted(exp.glob("study-*")),strict=True):
            if study["status"]!="complete":
                assert study["detail"]["status"]=="unsupported"
                continue
            assert len(study["runs"])==(6 if level=="standard" else 4)
            for r in study["runs"]:
                f=folder/r["id"]
                a=json.loads((f/"application/measured.json").read_text())
                assert a["deadline_failures"]+a["other_failures"]==a["failed"]
                assert a["completed"]+a["failed"]+a["missed_slots"]==a["offered"]
                if set(a["client_affinity"])!=set(a["server_affinity"]):
                    assert set(a["client_affinity"]).isdisjoint(a["server_affinity"])
                syscalls=r["quality"]["syscalls"]
                last=syscalls["last_unpaired_exit_ns"]
                if syscalls["loss"]:
                    assert type(last) is int and (last>0)==bool(syscalls["loss"]["unpaired_exits"])
                    if syscalls["all_unpaired_before_phase"]:
                        assert last<a["start_ns"]
                if level=="moderate" and study["scenario"]=="schedule":
                    assert a["completed"]>=30, "moderate load still lacks 30 verified completions; inspect its retained failures"
                outcomes.append(r["after"]["verdict"])
    observed=scores(outcomes)
    output = "replay-outcomes.json" if analysis_root else "fresh-outcomes.json"
    (reports/output).write_text(json.dumps(observed,indent=2)+"\n",encoding="utf-8")
    print(output, observed)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--analysis-root", type=Path, help="check replay reports against the original application records")
    parser.add_argument("--require-offline-order", action="store_true")
    args = parser.parse_args()
    if args.require_offline_order:
        for level in ("standard", "moderate"):
            verify_order(args.root/level)
    main(args.root, args.analysis_root)
