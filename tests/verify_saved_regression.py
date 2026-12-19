"""Compare archived WSL experiments without inventing application measurements."""
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"analysis"))
from run_metrics import read_run


def scan(path, kind):
    with path.open(encoding="utf-8") as f:
        return next(row for line in f if (row:=json.loads(line))["type"]==kind)


def main(saved, out, command):
    out.mkdir(exist_ok=True)
    manifests = []
    for label in ("healthy","contended"):
        runs = []
        for batch in ("m4.YUUZew","m5.JCIVQ6"):
            folder = saved/batch
            src = folder/(label+"-kernel.ndjson")
            target = scan(src,"kernel_target")
            cpu, = json.loads((folder/(label+"-cpu-context.json")).read_text())["cpu_contexts"]
            assert cpu["affinity_cpus"]==1
            kernel = next(line.split(maxsplit=1)[1] for line in (folder/"validation.log").read_text().splitlines()
                          if line.startswith("Linux "))
            environment = dict(kernel=kernel,affinity=[11],cpu_limit={"cores":cpu["cgroup_quota_cores"],"basis":cpu["quota_basis"]})
            path = src if batch.startswith("m5") else folder/(label+"-aggregate.ndjson")
            runs.append(dict(id=batch+"-"+label,capture=str(path.resolve()),environment=environment,
                             target={k:target[k] for k in ("tgid","process_start_ticks")}))
        cfg=json.loads((folder/"live-thresholds.json").read_text())
        cohort=dict(schema="traceos.benchmark",version=1,workload="M4-pinned-worker",condition=label,
                    parameters={"worker_duration_s":4.6},role="worker",primary="throughput_ops_s",
                    independent_pairs=False,profile=dict(window_ms=5000,thresholds=cfg),runs=runs)
        dest = out/(label+".json")
        dest.write_text(json.dumps(cohort,indent=2)+"\n",encoding="utf-8")
        manifests.append(str(dest))
    data = subprocess.check_output([*command,"--series",*manifests,"--json"],text=True)
    (out/"comparison.json").write_text(data,encoding="utf-8")
    report=json.loads(data)
    assert report["comparable_settings"] and report["application_result"]=="insufficient_application_evidence"
    assert not report["plausible_explanations"]
    for side, expected in (("baseline",[1472558,1326030]),("current",[2966897979,2963104304])):
        assert [r["metrics"]["runnable_wait_ns"]["value"] for r in report["runs"][side]]==expected
    assert [x["name"] for x in report["ranked_explanation_changes"]]==["scheduling_delay"]
    print("Saved M4/M5 CPU pairs: exact runnable totals, scheduling rank change and missing application endpoint verified.")
    for name, metric, expected in (("block-direct","block_p95_ns",128),("tcp-loopback","tcp_rtt_p50_ns",None),
                                   ("syscalls-tgid","syscalls_s",None),("ring-pressure","syscalls_s",None)):
        path=folder/(name+".ndjson")
        target=scan(path,"kernel_target")
        spec=dict(id=name,capture=str(path.resolve()),target={k:target[k] for k in ("tgid","process_start_ticks")},environment={})
        run=read_run(out,spec,cohort)
        m=run["metrics"][metric]
        assert m["value"] is not None and m["samples"]>0
        if expected:
            assert m["samples"]==expected
        if name=="ring-pressure":
            assert m["quality"]=="limited" and run["coverage"][0]["families"]["syscalls"]["loss"]["ring_drops"]==101002
        print(f"Saved {name}: {metric} verified from {m['samples']} samples; {m['quality']}.")
    path=folder/"m1-regression/workload.ndjson"
    proc=scan(path,"sample")
    target=dict(tgid=proc["pid"],process_start_ticks=proc["process_start_ticks"])
    spec=dict(id="procfs",capture=str(path.resolve()),target=target,environment={})
    report=read_run(out,spec,dict(cohort,workload="procfs-integration"))
    assert all(report["metrics"][k]["value"] is not None for k in
               ("cpu_one_core_pct","peak_rss_bytes","observed_thread_switches_s"))
    print("Saved procfs: CPU use, sampled RSS and observed thread context switches verified.")


if __name__=="__main__":
    main(Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3:])

