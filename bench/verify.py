"""Check trial and replay evidence independently of the timing loop."""
import hashlib
import json
import math
from pathlib import Path
import sys

from bench_report import report
from workloads import read, require, save, checksum


def verify(root):
    config = read(root/"manifest.json")
    report(root)
    first = (root/"REPORT.md").read_bytes()
    report(root)
    require(first == (root/"REPORT.md").read_bytes(), "report changed on regeneration")
    checks = dict(trials=0, procfs_spans=0, redraw_batches=[], samples=[], browser_deliveries=0,
                  c_collectors=0, report_sha256=hashlib.sha256(first).hexdigest())
    for work, block, mode in config["order"]:
        folder = root/f"{work}-{block}-{mode}"
        trial = read(folder/"trial.json")
        require(trial["valid"], "failed trial: "+folder.name)
        app = read(folder/"application.json")
        a,b = app["start_ns"],app["end_ns"]
        n = app["completed"]
        require(math.isclose(trial["throughput"],n*1e9/(b-a)),"timing mismatch")
        if work=="worker":
            require(checksum(n)==app["checksum"], "checksum mismatch")
        else:
            require(n+app["failed"]+app["missed_slots"]==app["offered"] and not app["wrong_replies"],"accounting")
            latencies = sorted(app["request_latencies_ns"])
            require(n==len(latencies), "missing replies")
            for p in (50,95,99):
                expected = latencies[(n*p+99)//100-1] if n>=30 else None
                require(expected==trial[f"p{p}_ns"],"quantile mismatch")
        checks["trials"] += 1
        if mode=="A":
            continue
        path = folder/"profile.ndjson" if mode in "BC" else next(folder.glob("state/*/procfs.ndjson"))
        with path.open("rb") as f:
            records, ids = [], []
            while line := f.readline():
                ids.append(f.tell())
                records.append(json.loads(line))
        require(records[0]["started_ns"]<=a<b<=records[-1]["ts_ns"],"incomplete phase span "+folder.name)
        if mode=="C":
            require(records[-1]["type"]=="kernel_end" and not records[-1]["error"] and trial["loss"], "kernel footer")
            require(all(r["tgid"]==trial["pid"] for r in records if r["type"]=="kernel_event"), "foreign event")
            checks["c_collectors"] += 1
            continue
        require(records[-1]["type"]=="end","missing procfs footer")
        samples = [r for r in records if r["type"]=="sample" and r["scope"]=="process"]
        identities = {(r["pid"],r["process_start_ticks"]) for r in samples}
        require(len(identities)==1 and samples[0]["pid"]==trial["pid"],"generation mismatch")
        count = sum(a<=r["ts_ns"]<=b for r in samples)
        require(count==trial["phase_samples"], "sample mismatch")
        checks["procfs_spans"] += 1
        checks["samples"].append(count)
        if mode=="E":
            audit = read(folder/"live.json")
            require(audit["cursors"]==ids[:len(audit["cursors"])], "SSE gap")
            require(trial["phase_redraw_batches"]>=2 and len(audit["opens"])==1, "no live dashboard")
            checks["browser_deliveries"] += len(audit["cursors"])
            checks["redraw_batches"].append(trial["phase_redraw_batches"])
    require(read(root/"dashboard.json")["sse"]["exact_prefix"],"resume mismatch")
    require(read(root/"reference.json")["ordered_aggregates"]==84, "missing aggregates")
    for size in ("small","medium","large"):
        require(len(read(root/size/"timing.json"))==4,"incomplete timing")
    save(root/"verified.json",checks)
    print("Evidence checks passed",checks["trials"],"trials")


if __name__=="__main__":
    verify(Path(sys.argv[1]))
