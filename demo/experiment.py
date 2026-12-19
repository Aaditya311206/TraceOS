"""Run bounded, localhost-only TraceOS experiments inside Linux."""
import argparse
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import platform
import random
import shutil
import subprocess
import sys
import threading
import time
import traceback

from assess import TRUTH, assess, summarize

WORKLOAD = "lookup-v1"
MIB = 1024**2


def write(path, value):
    with path.open("x", encoding="utf-8") as out:
        json.dump(value,out,indent=2,allow_nan=False)
        out.write("\n")


def rows(path):
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


def wait_record(path, process, kind=None):
    deadline = time.monotonic()+6
    with path.open("rb") as stream:
        pending = b""
        while time.monotonic()<deadline:
            pending += stream.read(65536)
            lines = pending.split(b"\n")
            pending = lines.pop()
            for line in lines:
                obj = json.loads(line)
                if kind is None or obj.get("type")==kind:
                    return obj
            if process.poll() is not None:
                raise RuntimeError(f"{path.name} ended before readiness (exit {process.returncode})")
            time.sleep(.02)
    raise TimeoutError(f"{path.name} readiness timeout")


def run_to(path, cmd, timeout=60):
    with path.open("x",encoding="utf-8") as output:
        subprocess.run(list(map(str,cmd)),stdout=output,check=True,timeout=timeout)


def aggregate_trial(trace, procfs, kernel, output):
    run_to(output, [trace, "aggregate", "--procfs", procfs, "--kernel", kernel,
                    "--window-ms", 1000, "--max-buffered", 16384,
                    "--offline-kernel-event-limit", 1_000_000], timeout=180)


class KernelCapture:
    def __init__(self, stack, command, path, limit):
        errors = stack.enter_context(path.with_suffix(".stderr").open("x"))
        self.proc = subprocess.Popen(command,stdout=subprocess.PIPE,stderr=errors)
        self.ready = threading.Event()
        self.problem = None
        self.path = path
        self.limit = limit
        self.thread = threading.Thread(target=self.drain,daemon=True)
        self.thread.start()
        stack.callback(self.finish)

    def drain(self):
        try:
            with self.proc.stdout as pipe, self.path.open("xb") as output:
                size = 0
                for line in pipe:
                    size += len(line)
                    if size>self.limit:
                        self.problem = "kernel capture exceeded the experiment byte limit"
                        continue
                    output.write(line)
                    if not self.ready.is_set():
                        meta = json.loads(line)
                        if meta["type"]=="kernel_ready":
                            if not meta["active"]:
                                self.problem = "no active kernel family"
                            self.ready.set()
        except Exception as exc:
            self.problem = str(exc)
        finally:
            self.ready.set()

    def finish(self):
        # The privileged collector owns a short duration timer. Let it detach normally.
        try:
            self.proc.wait(timeout=14)
        except subprocess.TimeoutExpired:
            stop(self.proc)
        self.thread.join(timeout=3)

    def check(self):
        self.finish()
        if self.problem or self.proc.returncode or self.thread.is_alive():
            raise RuntimeError(self.problem or f"kernel collection failed ({self.proc.returncode})")


def perform(build, folder, scenario, bad, cpus, native, args, limit):
    for name in ("telemetry","application","analysis"):
        (folder/name).mkdir(parents=True)
    tel, app, analysis = (folder/n for n in ("telemetry","application","analysis"))
    trace = str(build/"traceos")
    proc_path, kernel_path = tel/"process.ndjson",tel/"events.ndjson"
    capture_duration = math.ceil(args.duration_ms/1000)+4
    rounds = 192 if scenario in ("schedule","cpu") else 24
    with ExitStack() as stack:
        server_out = stack.enter_context((app/"server.ndjson").open("x"))
        server_err = stack.enter_context((app/"server.stderr").open("x"))
        command = ["taskset","-c",",".join(map(str,cpus)),str(build/"traceos-demo-server"),
                   "--workers",str(args.workers),"--rounds",str(rounds),"--scenario",scenario,
                   "--variant","inefficient" if bad else "corrected","--lifetime","40","--data-dir",str(native)]
        if scenario=="schedule":
            command.extend(["--yield-every",str(args.yield_every)])
        server = subprocess.Popen(command,stdout=server_out,stderr=server_err)
        stack.callback(stop,server)
        ready = wait_record(app/"server.ndjson",server)
        if ready["pid"]!=server.pid:
            raise RuntimeError("server identity mismatch")
        if sorted(os.sched_getaffinity(server.pid))!=cpus:
            raise RuntimeError("server CPU placement differs from design")
        kernel = KernelCapture(stack,["sudo","-n","--",trace,"kernel","--pid",str(server.pid),
                                      "--family","all","--duration",str(capture_duration)],kernel_path,limit)
        if not kernel.ready.wait(8) or kernel.problem or kernel.proc.poll() is not None:
            raise RuntimeError(kernel.problem or "kernel readiness failed")
        proc_out = stack.enter_context(proc_path.open("x"))
        proc = subprocess.Popen([trace,"profile","--workload",WORKLOAD,"--pid",str(server.pid),"--interval-ms","100",
                                 "--duration",str(capture_duration)],stdout=proc_out)
        stack.callback(stop,proc)
        wait_record(proc_path,proc,"sample")
        def snapshot():
            data = subprocess.check_output([trace,"cpu-context",str(server.pid)],text=True,timeout=3)
            item, = json.loads(data)["cpu_contexts"]
            return item
        snap = snapshot()
        identity = {k:snap[k] for k in ("tgid","process_start_ticks")}
        snapshots = [snap]
        client_out = stack.enter_context((app/"client.json").open("x"))
        client_args = [build/"traceos-demo-client","--port",ready["port"],"--rate",args.rate,
                       "--concurrency",args.concurrency,"--duration-ms",args.duration_ms,"--rounds",rounds]
        allowed=set(os.sched_getaffinity(0))
        client_cpus=sorted(allowed-set(cpus)) if args.isolate_client else []
        if client_cpus:
            client_args=["taskset","-c",",".join(map(str,client_cpus)),*client_args]
        # Keep attachment transitions in the raw capture ahead of the timed client window.
        if args.settle_ms:
            time.sleep(args.settle_ms/1000)
        client = subprocess.Popen(list(map(str,client_args)),stdout=client_out)
        stack.callback(stop,client)
        # taskset executes before client main. Record requested placement and verify it at runtime.
        placement=sorted(allowed)
        until=time.monotonic()+1
        while client.poll() is None:
            placement=sorted(os.sched_getaffinity(client.pid))
            if not client_cpus or placement==client_cpus:
                break
            if time.monotonic()>=until:
                raise RuntimeError("load generator affinity mismatch")
            time.sleep(.001)
        if client_cpus and placement!=client_cpus:
            raise RuntimeError("load generator isolation unavailable")
        deadline = time.monotonic()+args.duration_ms/1000+5
        while client.poll() is None:
            if time.monotonic()>=deadline:
                raise TimeoutError("benchmark client deadline")
            try:
                client.wait(timeout=.45)
            except subprocess.TimeoutExpired:
                item = snapshot()
                if any(item[k]!=v for k,v in identity.items()):
                    raise RuntimeError("target generation changed")
                snapshots.append(item)
        write(tel/"context.json",{"cpu_contexts":snapshots})
        if client.returncode:
            raise RuntimeError(f"client verification failed ({client.returncode})")
        kernel.check()
        if proc.wait(timeout=capture_duration+2)!=0:
            raise RuntimeError("procfs capture failed")
        server.terminate()
        if server.wait(timeout=4)!=0:
            raise RuntimeError("server shutdown failed")
        summary = rows(app/"server.ndjson")[-1]
    measured = json.loads((app/"client.json").read_text())
    measured.update(identity,workload=WORKLOAD,boot_id=snap["boot_id"],pid_namespace_inode=snap["pid_namespace_inode"])
    measured["client_affinity"]=placement
    measured["server_affinity"]=cpus
    write(app/"measured.json",measured)
    if (measured["wrong_replies"] or measured["attempted"]!=measured["completed"]+measured["failed"]
            or measured["offered"]!=measured["attempted"]+measured["missed_slots"]
            or len(measured["request_latencies_ns"])!=measured["completed"]
            or summary["completed"]<measured["completed"]
            or (not measured["failed"] and (summary["completed"]!=measured["completed"] or summary["failed"]))
            or not (summary["completed"] or summary["failed"])):
        raise RuntimeError("application validation failed; inspect server and client records")
    aggregate = analysis/"aggregate.ndjson"
    aggregate_trial(trace, proc_path, kernel_path, aggregate)
    # Require the complete timed application phase to have both source clocks available.
    aggregate_rows = rows(aggregate)
    header, footer = aggregate_rows[0],aggregate_rows[-1]
    if (not header["aligned_captures"] or not footer["source_overlap_ns"]
            or not all(src["starts_at_ns"]<=measured["start_ns"] for src in header["inputs"])
            or not all(src["ended"] and src["end_ns"]>=measured["end_ns"] for src in footer["inputs"])):
        raise RuntimeError("application phase lacks complete simultaneous source coverage")
    for verb in ("detect","diagnose"):
        args_cli = [trace,verb,aggregate,"--evidence",tel/"context.json"]
        run_to(analysis/(verb+".ndjson"),[*args_cli,"--json"])
        run_to(analysis/(verb+".txt"),args_cli)
    ground_check = assess(scenario,bad,identity,measured,rows(analysis/"diagnose.ndjson"))
    ground_check["application"] = {k:measured[k] for k in ("offered","attempted","completed","failed","missed_slots")}
    env = dict(kernel=platform.release(),arch=platform.machine(),online_cpus=os.cpu_count(),affinity=cpus,
               memory_bytes=os.sysconf("SC_PAGE_SIZE")*os.sysconf("SC_PHYS_PAGES"),
               cpu_limit={"cores":snap["cgroup_quota_cores"],"basis":snap["quota_basis"]})
    spec = dict(target=identity,environment=env,capture=str(aggregate.relative_to(folder.parent)),
                application=str((app/"measured.json").relative_to(folder.parent)),
                evidence=str((tel/"context.json").relative_to(folder.parent)))
    return spec,ground_check


def study(build,root,scenario,args,seed):
    root.mkdir()
    allowed = sorted(os.sched_getaffinity(0))
    cpus = allowed[-1:] if scenario in ("cpu","schedule") else allowed[-min(4,len(allowed)):]
    native = Path("/var/tmp")
    storage = None
    if scenario=="disk":
        from storage import StorageUnavailable, storage as direct_fixture
        try:
            native,storage = direct_fixture()
        except StorageUnavailable as exc:
            return dict(status="unsupported",reason=str(exc))
    labels = ("A","B")
    rng = random.Random(seed)
    measured = []
    schedule = []
    manifests = {label:dict(schema="traceos.benchmark",version=1,workload=WORKLOAD,role="server",
                            parameters=dict(rate=args.rate,workers=args.workers,concurrency=args.concurrency,
                                            yield_every=args.yield_every,client_isolation_requested=args.isolate_client,settle_ms=args.settle_ms,
                                            duration_ms=args.duration_ms,rounds=192 if scenario in ("cpu","schedule") else 24),
                            profile=dict(window_ms=1000,interval_ms=100,filter_scope="tgid",family="all"),
                            primary=args.primary,independent_pairs=True,condition=label,runs=[]) for label in labels}
    for pair in range(args.pairs+1):
        order=list(labels)
        rng.shuffle(order)
        for label in order:
            schedule.append(dict(run=f"r{len(schedule):03}",pair=f"p{pair}",warmup=pair==0,condition=label))
    write(root/"ground-truth.json",dict(scenario=scenario,expected=TRUTH[scenario][0],corrected="A",inefficient="B",
                                        seed=seed,storage=storage,schedule=schedule))
    for entry in schedule:
        used = sum(f.stat().st_size for f in root.parent.rglob("*") if f.is_file())
        limit = min(96*MIB,args.budget_mib*MIB-used-32*MIB,shutil.disk_usage(root).free-256*MIB)
        if limit<8*MIB:
            raise RuntimeError("insufficient remaining capture budget or disk headroom")
        folder=root/entry["run"]
        spec,score=perform(build,folder,scenario,entry["condition"]=="B",cpus,native,args,limit)
        spec.update(id=entry["run"],pair=entry["pair"],warmup=entry["warmup"])
        manifests[entry["condition"]]["runs"].append(spec)
        score.update(entry)
        write(folder/"assessment.json",score)
        if not entry["warmup"]:
            measured.append(score)
        print(root.name,entry["run"],entry["condition"],"window",score["verdict"],"matched",score["matched_hypothesis"],
              "supported",score["supported_ranking"],"all_ranked",score["actual_ranking"],flush=True)
    for label,spec in manifests.items():
        write(root/(label+".json"),spec)
    command=[build/"traceos","compare","--series",root/"A.json",root/"B.json"]
    run_to(root/"comparison.json",[*command,"--json"],180)
    run_to(root/"comparison.txt",command,180)
    result = summarize(json.loads((root/"comparison.json").read_text()),measured)
    return dict(status="completed" if result["comparable"] else "incomparable",**result)


def main():
    p=argparse.ArgumentParser(description="Run controlled localhost profiling experiments")
    p.add_argument("--build",required=True,type=Path)
    p.add_argument("--output",required=True,type=Path,help="new directory")
    p.add_argument("--scenario",choices=["all",*TRUTH],default="all")
    for name,default,low,high in (("pairs",3,2,8),("workers",4,1,16),("concurrency",8,1,32),
                                  ("rate",240,1,800),("duration-ms",2000,500,4000),("budget-mib",2048,128,8192)):
        p.add_argument("--"+name,type=int,choices=range(low,high+1),default=default,metavar=f"{low}..{high}")
    p.add_argument("--settle-ms",type=int,choices=range(0,501),default=0,metavar="0..500")
    p.add_argument("--yield-every",type=int,choices=range(1,513),default=1,metavar="1..512")
    p.add_argument("--isolate-client",action="store_true",help="pin load generator outside server affinity when available")
    p.add_argument("--primary",choices=["throughput_ops_s","request_p95_ns"],default="request_p95_ns")
    p.add_argument("--seed",type=int,help="repeat a schedule")
    args=p.parse_args()
    args.output=args.output.resolve()
    args.output.mkdir(parents=True,exist_ok=False)
    seed=args.seed if args.seed is not None else random.SystemRandom().getrandbits(63)
    results={}
    for i,scenario in enumerate(TRUTH if args.scenario=="all" else [args.scenario]):
        folder=args.output/f"study-{i+1}"
        try:
            results[scenario]=study(args.build.resolve(),folder,scenario,args,seed+i)
        except (RuntimeError,ValueError,OSError,subprocess.SubprocessError) as exc:
            with (folder/"failure.log").open("x", encoding="utf-8") as log:
                traceback.print_exc(file=log)
            results[scenario]=dict(status="failed",reason=str(exc))
        write(folder/"result.json",results[scenario])
    write(args.output/"results.json",results)
    with (args.output/"summary.txt").open("x") as out:
        for scenario,r in results.items():
            line=f"{scenario}: {r['status']}"
            if r["status"]=="completed":
                line+=f" | {r['application_result']} | {r['verdict_counts']} | requests {r['request_counts']}"
                for key in ("throughput_ops_s","request_p95_ns"):
                    m=r["metrics"][key]
                    line+=f" | {key} corrected {m['baseline']['median']} -> inefficient {m['current']['median']}"
            else:
                line+=" | "+r.get("reason",str(r.get("warnings",[])))
            print(line,file=out)
            print(line)
    return int(any(r["status"] in ("incomparable","failed") for r in results.values()))


if __name__=="__main__":
    raise SystemExit(main())
