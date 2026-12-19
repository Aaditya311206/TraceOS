"""Freeze plans before any observations, then run one process group at a time."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import shutil
import subprocess as sp
import time
import traceback

from workloads import (ARCHIVE, BUILD, CLI, CPUS, ROOT, SETTINGS, dashboard_test,
                       read, require, save, trial)

SEED = 421073
# Predeclared independent schedules, neither setting appears in the M7.1 matrix.
DESIGNS = dict(lower=dict(rate=155, workers=3, yield_every=32, seed=80190),
               higher=dict(rate=285, workers=3, yield_every=4, seed=93183))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def power():
    paths = [*Path("/sys/class/power_supply").glob("*/online"),
             *Path("/sys/class/power_supply").glob("*/status"),
             *Path("/sys/devices/system/cpu").glob("cpu[0-9]*/cpufreq/scaling_governor"),
             Path("/sys/firmware/acpi/platform_profile")]
    return {str(p):p.read_text().strip() for p in paths if os.access(p, os.R_OK)}


def budget(root):
    require(shutil.disk_usage(root).free > 3*1024**3, "less than 3 GiB free")
    require(sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) < 4*1024**3, "4 GiB run guard")


def manifest(root, full, host):
    def output(*cmd):
        return sp.check_output(cmd, text=True).strip()
    files = output("git","ls-files","--cached","--others","--exclude-standard").splitlines()
    paths = [Path(p) for p in files if Path(p).is_file()]
    paths += [CLI, BUILD/"traceos-kernel", BUILD/"traceos-demo-server", BUILD/"traceos-demo-client", BUILD/"kernel_workload",
              *BUILD.glob("*.bpf.o"), *Path("frontend/dist/assets").glob("*.js")]
    save(root/"sha256.json", {str(p):digest(p) for p in sorted(paths)})
    shutil.copyfile(BUILD/"compile_commands.json",root/"compile_commands.json")
    rng = random.Random(SEED)
    modes = "ABCDE" if host else "ABDE"
    order = [(w,b,m) for w in ("worker","server") for b in range(9 if full else 2)
             for m in rng.sample(modes,len(modes))]
    settings = dict(revision=output("git","rev-parse","HEAD"), status=output("git","status","--short"),
                    started=time.strftime("%FT%T%z"), kernel=platform.release(), cpu=next(
                        x.split(":")[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
                        if x.startswith("model name")), affinity=CPUS, power=power(), python=platform.python_version(),
                    compiler=output("c++","--version").splitlines()[0], clang=output("clang","--version").splitlines()[0],
                    bpf_flags="-target bpf -O2 -g -std=gnu17 -Wall -Wextra -Werror", node=output("node","--version"), archive=str(ARCHIVE), full=full, host=host,
                    probes=dict(A=[],B=["procfs"], C=["scheduler"], D=["procfs"], E=["procfs"]),
                    design=SETTINGS, seed=SEED, duration_ms=1500 if full else 800, warmup_block=0, order=order,
                    held_out=DESIGNS, pairs=2, held_out_ms=2000, settle_ms=200, concurrency=8)
    save(root/"manifest.json",settings)
    return settings


def run(root, full, host):
    require(os.geteuid()!=0 and len(CPUS)>1, "use non-root and two or more CPUs")
    budget(root)
    config = manifest(root, full, host)
    if not host:
        probe = sp.run([CLI,"kernel","--pid",str(os.getpid()),"--family","scheduler","--duration","1"],
                       stdout=sp.PIPE,stderr=sp.STDOUT,timeout=8)
        (root/"probe.log").write_bytes(probe.stdout)
    failed = []
    for workload, block, mode in config["order"]:
        budget(root)
        folder = root/f"{workload}-{block}-{mode}"
        folder.mkdir()
        row = dict(workload=workload,block=block,mode=mode,warmup=not block,valid=False,
                   started=time.strftime("%FT%T%z"), load=os.getloadavg(), power=power())
        try:
            row.update(trial(folder, workload, mode, config["duration_ms"]))
            row["valid"] = True
        except Exception as e:
            row["error"] = str(e)
            failed.append(folder.name)
            (folder/"failure.log").write_text(traceback.format_exc())
        save(folder/"trial.json", row)
        if mode == [m for w,b,m in config["order"] if w==workload and b==block][-1]:
            print(workload,block,"failed so far",len(failed),flush=True)
    folder = root/"dashboard"
    folder.mkdir()
    save(root/"dashboard.json", dashboard_test(folder, 60 if full else 2))
    save(root/"measurement-status.json",dict(failed=failed,power=power()))
    require(not failed, str(failed))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("--full", action="store_true")
    p.add_argument("--host", action="store_true")
    args = p.parse_args()
    run(args.root.resolve(),args.full,args.host)
