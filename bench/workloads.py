"""One controlled application phase with independently observed process trees."""
from contextlib import ExitStack
import hashlib
import json
import math
import os
from pathlib import Path
import select
import socket
import sqlite3
import subprocess as sp
import sys
import time
from urllib.request import Request, urlopen
import shutil

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / sub) for sub in ("demo", "tests")]
from experiment import stop, wait_record
from test_regression_live import WORKER

BUILD = ROOT / "build/m10-release"
CLI = BUILD / "traceos"
ARCHIVE = ROOT / ".traceos-results/native/m71.ZbzxVT"
PYTHON = os.getenv("TRACEOS_API_VENV", "build/m8-venv") + "/bin/python"
INTERVAL = 100
CPUS = sorted(os.sched_getaffinity(0))
SETTINGS = dict(target_cpu=CPUS[-1], client_cpu=CPUS[0], interval_ms=INTERVAL, rate=240,
                workers=4, concurrency=8, rounds=24, scenario="syscall", variant="corrected",
                worker_sha256=hashlib.sha256(WORKER.encode()).hexdigest())


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def read(path):
    return json.loads(path.read_bytes())


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def launch(stack, folder, args, **options):
    log = stack.enter_context((folder/"stderr.log").open("a"))
    child = sp.Popen(list(map(str, args)), stdin=sp.PIPE, stderr=log, **options)
    stack.callback(stop, child)
    return child


def ready(proc):
    require(select.select([proc.stdout], [], [], 15)[0] and proc.stdout.readline().strip() == b"ready",
            "readiness failed, see stderr.log")


def send(proc, command):
    proc.stdin.write((command+"\n").encode())
    proc.stdin.flush()


def http(url, payload=None, method=None):
    binary = isinstance(payload, bytes)
    data = payload if binary or payload is None else json.dumps(payload).encode()
    mime = "application/x-ndjson" if binary else "application/json"
    with urlopen(Request(url, data, {"Content-Type": mime}, method=method), timeout=60) as response:
        return json.load(response)


def api(stack, folder):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        code = """import uvicorn, sys
from backend.app import app
from fastapi.staticfiles import StaticFiles
app.mount('/', StaticFiles(directory='frontend/dist', html=True))
uvicorn.run(app, fd=int(sys.argv[1]), log_level='warning')
"""
        p = launch(stack, folder, [PYTHON, "-B", "-c", code, listener.fileno()],
                   pass_fds=[listener.fileno()], env=dict(os.environ, TRACEOS_STATE_DIR=str(folder/"state"),
                                                          TRACEOS_CLI=str(CLI)))
    for _ in range(120):
        require(p.poll() is None, "API exited")
        try:
            http(url+"/api/health")
            return p, url
        except OSError:
            time.sleep(.05)
    raise TimeoutError("API startup")


def profile(url, pid, duration):
    return http(url+"/api/sessions", dict(name="Benchmark", workload="benchmark", interval_ms=INTERVAL,
                duration_seconds=duration, targets=[dict(pid=pid)]))["id"]


def browser(stack, folder, url, sid, mode, seconds=0):
    proc = launch(stack, folder, ["node", "frontend/benchmark.mjs", url, sid, mode,
                                  folder/(mode+".json"), seconds], stdout=sp.PIPE)
    if mode != "timeline":
        ready(proc)
    return proc


def snapshot(roots):
    # Count CPU only for generations observed at both ends. PSS splits shared pages.
    result = {}
    for role, pid in roots.items():
        root = psutil.Process(pid)
        for p in [root, *root.children(recursive=True)]:
            try:
                kind = role
                if role == "api" and p.name() == "traceos":
                    kind = "collector"
                if role == "browser" and p.pid == pid:
                    kind = "driver"
                t = p.cpu_times()
                try:
                    pss = p.memory_full_info().pss
                except (psutil.AccessDenied, AttributeError):
                    pss = None
                result[str(p.pid)] = dict(role=kind, start=p.create_time(), cpu=t.user+t.system,
                                           rss=p.memory_info().rss, pss=pss, name=p.name())
            except psutil.NoSuchProcess:
                continue
    return dict(ns=time.monotonic_ns(), processes=result)


def usage(first, last):
    out = {}
    for role in {p["role"] for p in last["processes"].values()}:
        rows = {k:v for k,v in last["processes"].items() if v["role"] == role}
        matched = [v["cpu"]-first["processes"][k]["cpu"] for k,v in rows.items()
                   if first["processes"].get(k, {}).get("start") == v["start"]]
        out[role] = dict(n=len(rows), matched=len(matched),
                         cpu_pct=sum(matched)*1e11/(last["ns"]-first["ns"]) if matched and last["ns"]>first["ns"] else None,
                         rss=sum(v["rss"] for v in rows.values()),
                         pss=sum(v["pss"] for v in rows.values()) if all(v["pss"] is not None for v in rows.values()) else None)
    return out


def checksum(count):
    # Exponentiate the worker's affine recurrence modulo 2^32.
    a, b, value = 1664525, 1013904223, 0
    while count:
        if count & 1:
            value = (a*value+b) & 0xffffffff
        a, b = a*a & 0xffffffff, (a+1)*b & 0xffffffff
        count //= 2
    return value


def trial(folder, workload, mode, ms):
    roots = {}
    trace = folder/"profile.ndjson"
    with ExitStack() as stack:
        if workload == "worker":
            target = launch(stack, folder, [sys.executable, "-B", "-c", WORKER, CPUS[-1], ms*10**6], stdout=sp.PIPE)
            ready(target)
        else:
            server = folder/"server.ndjson"
            target = launch(stack, folder, ["taskset", "-c", CPUS[-1], BUILD/"traceos-demo-server",
                            "--workers", 4, "--rounds", 24, "--scenario", "syscall", "--variant", "corrected",
                            "--lifetime", 40, "--data-dir", folder], stdout=stack.enter_context(server.open("x")))
            address = wait_record(server, target)
            require(address["pid"] == target.pid, "server PID")
        require(os.sched_getaffinity(target.pid) == {CPUS[-1]}, "target affinity")
        identity = psutil.Process(target.pid).create_time()
        if mode in ("D", "E"):
            app, url = api(stack, folder)
            roots["api"] = app.pid
            sid = profile(url, target.pid, 10)
            trace = folder/"state"/sid/"procfs.ndjson"
            for _ in range(100):
                if trace.exists():
                    break
                time.sleep(.01)
            wait_record(trace, app, "sample")
            if mode == "E":
                dashboard = browser(stack, folder, url, sid, "live")
                roots["browser"] = dashboard.pid
        elif mode in ("B", "C"):
            args = ([CLI, "profile", "--interval-ms", INTERVAL, "--workload", "benchmark", "--duration", 10]
                    if mode == "B" else ["sudo", "-n", "--", CLI, "kernel", "--family", "scheduler", "--duration", 4])
            profiler = launch(stack, folder, [*args, "--pid", target.pid], stdout=stack.enter_context(trace.open("x")))
            header = wait_record(trace, profiler, "sample" if mode == "B" else "kernel_ready")
            if mode == "C":
                require(header["active"], "no scheduler probes")
            roots["collector"] = header.get("collector_pid", profiler.pid)
        time.sleep(.35)
        start = snapshot(roots)
        wall_offset = time.time_ns()-time.monotonic_ns()
        if workload == "worker":
            send(target, "go")
            require(select.select([target.stdout], [], [], 6)[0], "worker timeout")
            data = json.loads(target.stdout.readline())
        else:
            client = launch(stack, folder, ["taskset", "-c", CPUS[0], BUILD/"traceos-demo-client",
                            "--rate", 240, "--rounds", 24, "--duration-ms", ms, "--concurrency", 8,
                            "--port", address["port"]], stdout=stack.enter_context((folder/"client.json").open("x")))
            time.sleep(.05)
            require(os.sched_getaffinity(client.pid) == {CPUS[0]}, "client affinity")
            rc = client.wait(timeout=7)
            data = read(folder/"client.json")
        end = snapshot(roots)
        save(folder/"application.json", data)
        save(folder/"trees.json", [start, end])
        require(psutil.Process(target.pid).create_time() == identity, "target changed")
        first, last = data["start_ns"], data["end_ns"]
        require(start["ns"] <= first < last <= end["ns"] and last-first >= ms*10**6, "invalid phase duration")
        result = dict(pid=target.pid, start_ns=first, end_ns=last, completed=data["completed"],
                      throughput=data["completed"]*1e9/(last-first), resources=usage(start,end))
        if mode == "E":
            send(dashboard, "done")
            require(dashboard.wait(timeout=8) == 0, "browser failure")
            audit = read(folder/"live.json")
            draws = {n for t, label, n in audit["draws"] if first <= (audit["origin"]+t)*1e6-wall_offset <= last
                     and n and first <= audit["samples"][n-1][1] <= last}
            result["phase_redraw_batches"] = len(draws)
            require(len(draws) >= 2, "missing live redraws")
        if mode in ("D", "E"):
            http(url+"/api/sessions/"+sid+"/stop", {})
        elif mode == "B":
            profiler.terminate()
            profiler.wait(timeout=4)
        elif mode == "C":
            require(profiler.wait(timeout=7) == 0, "kernel collector failed")
        if mode != "A":
            items = [json.loads(line) for line in trace.open()]
            if mode == "C":
                require(items[0]["started_ns"] <= first and items[-1]["type"] == "kernel_end"
                        and items[-1]["ts_ns"] >= last, "kernel span")
                result["loss"] = [i for i in items if i["type"] == "kernel_loss"]
                result["hooks"] = [i["hook"] for i in items if i["type"] == "kernel_probe" and i["attached"]]
                require(any(i["type"]=="kernel_target" and i["tgid"]==target.pid for i in items)
                        and "sched_switch" in result["hooks"], "selection or scheduler coverage")
            else:
                times = [i["ts_ns"] for i in items if i["type"] == "sample" and i["pid"] == target.pid and not i["tid"]]
                require(times[0] <= first and times[-1] >= last-INTERVAL*2e6
                        and items[0]["interval_ms"] == INTERVAL, "procfs span")
                result["phase_samples"] = sum(first <= t <= last for t in times)
                require(result["phase_samples"] >= ms/INTERVAL*.8, "sparse collection")
        if workload == "worker":
            require(data["completed"] > 0 and checksum(data["completed"]) == data["checksum"], "worker checksum")
            send(target, "done")
            require(target.wait(timeout=3)==0, "worker exit")
        else:
            target.terminate()
            require(target.wait(timeout=4)==0, "server shutdown")
            summary = json.loads(server.read_text().splitlines()[-1])
            lat = sorted(data["request_latencies_ns"])
            require(not rc and not data["wrong_replies"] and len(lat)==data["completed"]
                    and data["attempted"] == len(lat)+data["failed"]
                    and data["attempted"]+data["missed_slots"]==data["offered"]==ms*240//1000
                    and summary["completed"] >= len(lat)
                    and (data["failed"] or (summary["completed"]==len(lat) and not summary["failed"])), "reply accounting")
            result.update({k:data[k] for k in ("offered","attempted","failed","missed_slots","wrong_replies")})
            for p in (50,95,99):
                result[f"p{p}_ns"] = lat[math.ceil(len(lat)*p/100)-1] if len(lat)>=30 else None
        return result


def browser_peak_pss(snapshots):
    """Include the last sample. Skip absent browser trees and incomplete PSS."""
    totals = []
    for snap in snapshots:
        values = [p["pss"] for p in snap["processes"].values() if p["role"] == "browser"]
        if values and None not in values:
            totals.append(sum(values))
    return max(totals, default=None)


def dashboard_test(folder, seconds):
    with ExitStack() as stack:
        app, url = api(stack, folder)
        target = launch(stack, folder, [sys.executable, "-c", "import time\nwhile True: sum(range(120000)); time.sleep(.02)"])
        sid = profile(url, target.pid, seconds+25)
        capture = folder/"state"/sid/"procfs.ndjson"
        page = browser(stack, folder, url, sid, "resume", seconds)
        snapshots = []
        until = time.monotonic()+seconds+20
        while page.poll() is None:
            require(time.monotonic()<until, "resume test timeout")
            snapshots.append(snapshot(dict(browser=page.pid)))
            time.sleep(.5)
        require(page.returncode==0, "resume failed")
        http(url+"/api/sessions/"+sid+"/stop", {})
        save(folder/"memory.json", snapshots)
        a = read(folder/"resume.json")
        positions = []
        with capture.open("rb") as f:
            while f.readline() and f.tell() <= a["cursors"][-1]:
                positions.append(f.tell())
        sse = dict(first_sample_ms=a["samples"][0][0], first_render_ms=a["draws"][0][0],
                   resume_ms=a["samples"][a["before"]][0]-a["cut"], seconds=a["end"]/1000,
                   duplicates=len(a["cursors"])-len(set(a["cursors"])),
                   missing=len(set(positions)-set(a["cursors"])), exact_prefix=positions==a["cursors"],
                   records=len(positions), process_samples=len(a["samples"]),
                   peak_browser_pss=browser_peak_pss(snapshots))
        save(folder/"sse.json", sse)
        require(sse["exact_prefix"] and len(a["urls"])==2 and a["urls"][1].split("=")[-1]!="0", "resume cursor mismatch")
        # Bootstrap a matching historical procfs session in the isolated store, then use the real upload.
        trial_dir = ARCHIVE/"standard/study-4/r003"
        raw = (trial_dir/"telemetry/events.ndjson").read_bytes()
        data = read(trial_dir/"application/measured.json")
        fixture = "e"*32
        state = folder/"state"
        (state/fixture).mkdir()
        shutil.copyfile(trial_dir/"telemetry/process.ndjson", state/fixture/"procfs.ndjson")
        targets = [dict(pid=data["tgid"], start_ticks=data["process_start_ticks"], threads=[])]
        with sqlite3.connect(state/"sessions.sqlite3") as db:
            db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, 6, 100, 'completed', 0, 6, 'duration')",
                       (fixture, "Native disk capture", data["workload"], json.dumps(targets)))
        http(url+"/api/sessions/"+fixture+"/kernel", raw, "PUT")
        p = browser(stack, folder, url, fixture, "timeline")
        require(p.wait(timeout=40)==0, "timeline failed")
        observed = read(folder/"timeline.json")
        count = sum(json.loads(line)["type"]=="kernel_event" for line in raw.splitlines())
        require(observed["sha256"]==hashlib.sha256(raw).hexdigest() and count>5000
                and f"{count:,} matching" in observed["preview"], "timeline count or download mismatch")
        return dict(sse=sse, timeline=observed, events=count)
