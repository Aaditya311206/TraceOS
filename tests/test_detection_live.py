"""Compare one pinned worker with the same worker under CPU contention."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys

WORKER = """
import os, sys, time
os.sched_setaffinity(0, {int(sys.argv[1])})
print('ready', flush=True)
if sys.stdin.readline() != 'go\\n':
    raise SystemExit(1)
deadline = time.monotonic() + 4.6
value = 0
while time.monotonic() < deadline:
    value = (value * 1664525 + 1013904223) & 0xffffffff
"""


def track(stack, process):
    def stop():
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=6)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    stack.callback(stop)
    return process


def live(traceos, results, label, competitors):
    capture = results / (label + "-kernel.ndjson")
    cpu = max(os.sched_getaffinity(0))
    with ExitStack() as stack:
        work = []
        for _ in range(1 + competitors):
            child = track(stack, subprocess.Popen(
                [sys.executable, "-B", "-c", WORKER, str(cpu)], text=True,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            ))
            assert child.stdout.readline().strip() == "ready"
            work.append(child)
        target = work[0].pid
        stderr = stack.enter_context((results / (label + "-kernel.stderr")).open("w", encoding="utf-8"))
        tracer = track(stack, subprocess.Popen(
            ["sudo", "-n", "--", traceos, "kernel", "--family", "scheduler",
             "--pid", str(target), "--duration", "4"], stdout=subprocess.PIPE, stderr=stderr, text=True,
        ))
        output = stack.enter_context(capture.open("w", encoding="utf-8"))
        for line in tracer.stdout:
            output.write(line)
            row = json.loads(line)
            if row["type"] == "kernel_ready":
                assert row["active"], "scheduler hooks unavailable"
                break
        else:
            raise AssertionError("scheduler collector ended early")
        cpu_context = subprocess.check_output([traceos, "cpu-context", str(target)], text=True, timeout=3)
        (results / (label + "-cpu-context.json")).write_text(cpu_context, encoding="utf-8")
        assert json.loads(cpu_context)["cpu_contexts"][0]["affinity_cpus"] == 1
        for child in work:
            child.stdin.write("go\n")
            child.stdin.flush()
        for line in tracer.stdout:
            output.write(line)
        assert tracer.wait(timeout=8) == 0
        assert all(child.wait(timeout=8) == 0 for child in work)

    aggregated = results / (label + "-aggregate.ndjson")
    with aggregated.open("w", encoding="utf-8") as output:
        subprocess.run([traceos, "aggregate", "--kernel", str(capture), "--window-ms", "5000"],
                       stdout=output, check=True)
    result = results / (label + "-findings.ndjson")
    with result.open("w", encoding="utf-8") as output:
        subprocess.run([traceos, "detect", str(aggregated), "--thresholds", str(results / "live-thresholds.json"),
                        "--json"], stdout=output, check=True)
    rows = [json.loads(line) for line in result.read_text(encoding="utf-8").splitlines()]
    findings = [row for row in rows if row.get("category") == "scheduler_wait"]
    if competitors:
        found, = findings
        assert found["process"]["tgid"] == target
        assert found["evidence_quality"]["grade"] == "measured"
    else:
        assert not findings, findings
    observed = [json.loads(line) for line in capture.read_text(encoding="utf-8").splitlines()]
    assert any(row.get("event") == "on_cpu" for row in observed)
    assert all(row["tgid"] == target for row in observed if row["type"] == "kernel_event")
    print(f"{label}: CPU {cpu}, {competitors} competing processes, {len(findings)} scheduler-wait findings.",
          flush=True)


if __name__ == "__main__":
    binary, output = sys.argv[1:]
    directory = Path(output)
    (directory / "live-thresholds.json").write_text(
        '{"minimum_latency_samples":12,"scheduler_wait_wall":0.18,"scheduler_p95_ms":4}\n',
        encoding="utf-8",
    )
    live(binary, directory, "healthy", 0)
    live(binary, directory, "contended", 3)
