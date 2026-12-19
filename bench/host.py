"""Privileged collectors are launched separately. The runner and application stay unprivileged."""
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess as sp
import sys
import time

from measure import budget
from workloads import BUILD, CLI, launch, read, require, save, send
from evidence import diagnostics, inventory


def released(hooks):
    ids = {h["program_id"] for h in hooks}
    require(ids and 0 not in ids, "missing program IDs")
    for _ in range(30):
        programs = json.loads(sp.check_output(["sudo","-n","bpftool","-j","prog","show"],timeout=5))
        if not ids.intersection(p["id"] for p in programs):
            return True
        time.sleep(.15)
    raise RuntimeError("collector program still loaded")


def stress(folder, mode, count):
    folder.mkdir()
    path = folder/"events.ndjson"
    with ExitStack() as stack, path.open("xb") as out:
        subjects = [launch(stack,folder,[BUILD/"kernel_workload"],stdout=sp.PIPE) for _ in range(2)]
        for child in subjects:
            require(int(child.stdout.readline().split()[0])==child.pid, "identity")
        tracer = launch(stack,folder,["sudo","-n","--",CLI,"kernel","--pid",subjects[0].pid,
                                     "--family","syscalls","--duration",3],stdout=sp.PIPE)
        for line in tracer.stdout:
            out.write(line)
            row = json.loads(line)
            if row["type"]=="kernel_ready":
                require(row["active"], "syscall attachment")
                break
        else:
            raise RuntimeError("missing readiness record")
        start = time.monotonic_ns()
        send(subjects[0],str(count))
        send(subjects[1],"200")
        if mode=="stall":
            require(subjects[0].wait(timeout=5)==0, "burst timeout")
        while chunk := tracer.stdout.read(16384):
            out.write(chunk)
            require(out.tell()<64*1024**2,"stress storage guard")
            if mode=="slow":
                time.sleep(.005)
        require(tracer.wait(timeout=8)==0 and all(c.wait(timeout=4)==0 for c in subjects), "workload failed")
        end = time.monotonic_ns()
    result = inventory(path)
    require(result["observed_pids"]==[subjects[0].pid] and result["events"]>0, "wrong target")
    result.update(mode=mode, repetitions=count, excluded_pid=subjects[1].pid, drain_seconds=(end-start)/1e9,
                  released=released(result["hooks"]))
    return result


def probe_tests(root, full):
    folder = root/"pressure"
    folder.mkdir()
    results = {}
    for mode, counts in [("normal",[500,5000,15000]),("slow",[500,5000,30000]),("stall",[30000,120000])]:
        for n in counts if full else counts[-1:]:
            budget(root)
            case = f"{mode}-{n}"
            results[case] = stress(folder/case,mode,n)
            save(root/"stress.json",results)
    for script,args,names in [
            ("test_kernel.py",[BUILD/"kernel_workload"],["scheduler","syscalls-tgid","syscalls-tid","signal-cleanup","ring-pressure"]),
            ("test_io_network.py",[],["block-direct","tcp-loopback","representative-guest-io","representative-loopback"])]:
        sp.run([sys.executable,"-B","tests/"+script,CLI,*args,folder],check=True,timeout=200)
        for name in names:
            results[name] = dict(inventory(folder/(name+".ndjson")), released=True)
        save(root/"stress.json",results)
    for case,record in results.items():
        for f in record["families"].values():
            require(not f["file_gap"] and not f["delivery_gap"],case+" delivery mismatch")
    require(results["stall-120000"]["families"]["syscalls"]["ring_drops"]>0,"saturation unconfirmed")


def held_out(root, level):
    budget(root)
    config = read(root/"manifest.json")
    design = config["held_out"][level]
    dest = root/level
    sp.run([sys.executable,"-B","demo/experiment.py","--build",BUILD,"--output",dest,
            "--isolate-client","--settle-ms",str(config["settle_ms"]),"--pairs",str(config["pairs"]),
            "--duration-ms",str(config["held_out_ms"]),"--concurrency",str(config["concurrency"]),
            "--budget-mib","1200",*[v for k,n in design.items() for v in ("--"+k.replace("_","-"),str(n))]],
           check=True,timeout=800)
    sp.run([sys.executable,"-B","demo/refine.py",dest,root/(level+"-analysis")],check=True,timeout=180)
    save(root/(level+"-outcomes.json"),diagnostics(root,[level]))


if __name__=="__main__":
    base = Path(sys.argv[1]).resolve()
    task = sys.argv[2]
    plan = read(base/"manifest.json")
    require(plan["host"], "host mode required")
    if task=="stress":
        probe_tests(base,plan["full"])
    elif task=="score":
        save(base/"held-out.json",diagnostics(base,list(plan["held_out"])))
    else:
        held_out(base,task)
