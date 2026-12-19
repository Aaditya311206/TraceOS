"""Paired WSL experiment. The worker counts and times its own completed operations."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import subprocess
import sys

from test_detection_live import track

WORKLOAD = "lcg-batch-v1"
DURATION_NS = 2_800_000_000
WORKER = """
import json,os,sys,time
os.sched_setaffinity(0,{int(sys.argv[1])})
print("ready",flush=True)
if sys.stdin.readline().strip() != "go":
    raise SystemExit(1)
start = time.monotonic_ns()
now = start
value = completed = 0
while now-start < int(sys.argv[2]):
    for _ in range(256):
        value = (value*1664525+1013904223) & 0xffffffff
    completed += 256
    now = time.monotonic_ns()
print(json.dumps(dict(start_ns=start,end_ns=now,completed=completed,checksum=value)),flush=True)
if sys.stdin.readline().strip() != "done":
    raise SystemExit(1)
"""


def write(path, obj):
    path.write_text(json.dumps(obj, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def trial(binary, directory, label, block, cpu):
    name = f"{block}-{label}"
    capture = directory / (name + ".ndjson")
    with ExitStack() as stack:
        workers = []
        for _ in range(1 if label=="healthy" else 4):
            cmd = [sys.executable, "-B", "-c", WORKER, str(cpu), str(DURATION_NS)]
            child = track(stack, subprocess.Popen(cmd, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE))
            assert child.stdout.readline().strip() == "ready"
            workers.append(child)
        target = workers[0].pid
        errors = stack.enter_context((directory/(name+".stderr")).open("w", encoding="utf-8"))
        tracer = track(stack, subprocess.Popen(["sudo","-n","--",binary,"kernel","--family","scheduler",
                                                "--pid",str(target),"--duration","4"], text=True,
                                               stdout=subprocess.PIPE,stderr=errors))
        stream = stack.enter_context(capture.open("x",encoding="utf-8"))
        for line in tracer.stdout:
            stream.write(line)
            row = json.loads(line)
            if row["type"]=="kernel_ready":
                assert row["active"]
                break
        else:
            raise AssertionError("collector ended before readiness")
        context = json.loads(subprocess.check_output([binary,"cpu-context",str(target)],text=True,timeout=4))
        write(directory/(name+"-context.json"),context)
        snap, = context["cpu_contexts"]
        assert os.sched_getaffinity(target)=={cpu} and snap["affinity_cpus"]==1
        for child in reversed(workers):
            child.stdin.write("go\n")
            child.stdin.flush()
        for line in tracer.stdout:
            stream.write(line)
        assert tracer.wait(timeout=6)==0
        data = json.loads(workers[0].stdout.readline())
        for child in workers:
            child.stdin.write("done\n")
            child.stdin.flush()
        assert all(child.wait(timeout=6)==0 for child in workers)
    identity = {k:snap[k] for k in ("tgid","process_start_ticks")}
    app_path = directory/(name+"-application.json")
    write(app_path,dict(data,workload=WORKLOAD,clock="CLOCK_MONOTONIC",**identity,
                        boot_id=snap["boot_id"],pid_namespace_inode=snap["pid_namespace_inode"]))
    env = dict(kernel=platform.release(), arch=platform.machine(), online_cpus=os.cpu_count(),
               affinity=[cpu], memory_bytes=os.sysconf("SC_PAGE_SIZE")*os.sysconf("SC_PHYS_PAGES"),
               cpu_limit={"cores":snap["cgroup_quota_cores"],"basis":snap["quota_basis"]},
               python=platform.python_version())
    print(name, data["completed"],"operations in",data["end_ns"]-data["start_ns"],"ns",flush=True)
    return dict(id=name,pair=block,warmup=block=="warmup",environment=env,target=identity,
                capture=capture.name,application=app_path.name,evidence=name+"-context.json")


def main(binary, directory):
    directory.mkdir()
    cpu = max(os.sched_getaffinity(0))
    base = dict(schema="traceos.benchmark",version=1,workload=WORKLOAD,role="worker",
                parameters=dict(duration_ns=DURATION_NS,batch=256,worker_sha256=hashlib.sha256(WORKER.encode()).hexdigest()),
                profile=dict(window_ms=5000, family="scheduler",duration_s=4,
                             thresholds={"minimum_latency_samples":12,"scheduler_p95_ms":4,"scheduler_wait_wall":0.18}),
                independent_pairs=True,primary="throughput_ops_s")
    cohorts = {label:dict(base, condition=label,runs=[]) for label in ("healthy","contended")}
    schedule = []
    for block in ["warmup",*(f"pair-{i}" for i in range(1,9))]:
        order = list(cohorts)
        random.SystemRandom().shuffle(order)
        schedule.append([block,order])
    write(directory/"order.json",schedule)
    for block,order in schedule:
        for label in order:
            cohorts[label]["runs"].append(trial(binary,directory,label,block,cpu))
            write(directory/(label+".json"),cohorts[label])
    args = [binary,"compare","--series",str(directory/"healthy.json"),str(directory/"contended.json")]
    out = directory/"comparison.json"
    with out.open("w",encoding="utf-8") as f:
        subprocess.run([*args,"--json"],stdout=f,check=True)
    with (directory/"comparison.txt").open("w",encoding="utf-8") as f:
        subprocess.run(args,stdout=f,check=True)
    report = json.loads(out.read_text(encoding="utf-8"))
    primary = next(x for x in report["metric_changes"] if x["metric"]==report["primary"])
    assert primary["baseline"]["n"]==primary["current"]["n"]==8
    assert report["comparable_settings"] and report["application_result"] in ("supported_regression","observed_regressed")
    assert primary["percent_change"] < -20, primary
    delay = next(e for e in report["plausible_explanations"] if e["candidate"]=="scheduling_delay")
    assert len(delay["witnesses"])>=5, delay
    print("Repeated workload:",primary,"inference:",report["inference"],"scheduler witnesses:",len(delay["witnesses"]))


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))

