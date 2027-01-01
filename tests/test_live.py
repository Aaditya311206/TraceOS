"""Run the CLI against owned Linux tasks and keep its actual captures."""

import json
import os
import signal
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

BINARY = sys.argv[1]
ARTIFACTS = Path(os.environ.get("TRACEOS_TEST_ARTIFACTS", sys.argv[2]))
ARTIFACTS.mkdir(parents=True, exist_ok=True)
HEAVY = """
import threading
import time
def busy():
    end = time.monotonic() + 20
    while time.monotonic() < end:
        for n in range(3000):
            n ** 2
threads = [threading.Thread(target=busy) for _ in range(2)]
for thread in threads:
    thread.start()
print("ready", flush=True)
for thread in threads:
    thread.join()
"""
NAMED = """
import ctypes, time
ctypes.CDLL(None).prctl(15, "caf\\u00e9-\\u65e5\\u672c\\u8a9e\\u8a9e".encode(), 0, 0, 0)
print("ready", flush=True)
time.sleep(20)
"""
SHORT = """
import time
print("ready", flush=True)
time.sleep(20)
"""


def owned_process(stack, program):
    process = subprocess.Popen([sys.executable, "-u", "-c", program], stdout=subprocess.PIPE, text=True)

    def stop():
        if process.poll() is None:
            process.terminate()
        process.communicate(timeout=4)

    stack.callback(stop)
    assert process.stdout.readline() == "ready\n"
    return process


def cli(*args, timeout=10):
    return subprocess.run([BINARY, *args], check=True, capture_output=True, text=True, timeout=timeout).stdout


def main():
    doctor = cli("doctor")
    (ARTIFACTS / "doctor.txt").write_text(doctor, encoding="utf-8")
    assert "procfs: readable" in doctor and "Collector: procfs" in doctor
    with ExitStack() as stack:
        cpu, short = owned_process(stack, HEAVY), owned_process(stack, SHORT)
        capture = ARTIFACTS / "workload.ndjson"
        with subprocess.Popen(
            [BINARY, "profile", "--pid", str(cpu.pid), "--pid", str(short.pid), "--duration", "2",
             "--interval-ms", "100", "--workload", "procfs-integration"],
            stdout=subprocess.PIPE, text=True,
        ) as profiler:
            with capture.open("w", encoding="utf-8") as output:
                for line in profiler.stdout:
                    output.write(line)
                    event = json.loads(line)
                    if event["type"] == "sample" and event["pid"] == short.pid:
                        short.terminate()
                        short.wait(timeout=3)
                        break
                rest, _ = profiler.communicate(timeout=8)
                output.write(rest)
            assert profiler.returncode == 0
        events = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
        assert {event["pid"] for event in events if event["type"] == "sample"} == {cpu.pid, short.pid}
        assert any(event.get("event") == "process_exit_observed" and event["pid"] == short.pid for event in events)
        assert events[-1]["reason"] == "duration"
        report_text = cli("report", str(capture), "--json")
        (ARTIFACTS / "report.json").write_text(report_text, encoding="utf-8")
        report = json.loads(report_text)
        process = next(item for item in report["processes"] if item["pid"] == cpu.pid)
        assert process["cpu_percent_of_one_core"] > 0
        assert process["peak_sampled_rss_bytes"] > 0
        workers = [thread for thread in report["threads"] if thread["pid"] == cpu.pid and thread["tid"] != cpu.pid]
        assert len(workers) >= 2
        assert any(thread["counters"]["cpu_ticks"]["delta"] > 0 for thread in workers)
        assert any("voluntary_switches" in thread["counters"] for thread in workers)
        compare_text = cli("compare", str(capture), str(capture), "--json")
        (ARTIFACTS / "self-comparison.json").write_text(compare_text, encoding="utf-8")
        same = json.loads(compare_text)
        assert same["comparable_settings"] and same["metric_changes"]
        assert all(change["difference"] == 0 for change in same["metric_changes"])

        with subprocess.Popen(
            [BINARY, "profile", "--pid", str(cpu.pid), "--duration", "10", "--interval-ms", "100"],
            stdout=subprocess.PIPE, text=True,
        ) as profile:
            first = profile.stdout.readline()
            assert json.loads(first)["type"] == "meta"
            profile.send_signal(signal.SIGTERM)
            rest, _ = profile.communicate(timeout=5)
            assert profile.returncode == 0
            assert json.loads(rest.splitlines()[-1])["reason"] == "signal"
            (ARTIFACTS / "graceful-stop.ndjson").write_text(first + rest, encoding="utf-8")

        # The kernel keeps 15 bytes of a name, which cuts the last character here.
        named = owned_process(stack, NAMED)
        rows = [json.loads(line) for line in cli(
            "profile", "--pid", str(named.pid), "--duration", "1", "--workload", "caf\u00e9").splitlines()]
        assert rows[0]["workload"] == "caf\u00e9"
        assert {row["comm"] for row in rows if row["type"] == "sample"} == {"caf\u00e9-\u65e5\u672c\u8a9e"}

    bad = subprocess.run([BINARY, "profile", "--pid", "0"], capture_output=True, text=True, timeout=5)
    assert bad.returncode == 2 and "out-of-range" in bad.stderr
    missing = subprocess.run(
        [BINARY, "profile", "--pid", "2147483647"], capture_output=True, text=True, timeout=5)
    assert missing.returncode == 1 and "missing or unreadable" in missing.stderr
    print("Live workload, reports, graceful termination and negative CLI checks passed.")


if __name__ == "__main__":
    main()
