"""Capture both sources around one authorized workload and verify their alignment."""

from contextlib import ExitStack
import json
import subprocess
import sys
import time
from pathlib import Path


def run(traceos, workload, results):
    def track(stack, process):
        def stop():
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        stack.callback(stop)
        return process

    with ExitStack() as stack:
        work = track(stack, subprocess.Popen(
            [workload], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        ))
        pid, tid, syscall = map(int, work.stdout.readline().split())
        assert pid == work.pid
        proc_path, kernel_path = results / "joint-procfs.ndjson", results / "joint-kernel.ndjson"
        kernel_error = stack.enter_context((results / "joint-kernel.stderr").open("w", encoding="utf-8"))
        kernel = track(stack, subprocess.Popen(
            ["sudo", "-n", "--", traceos, "kernel", "--family", "syscalls", "--pid", str(pid), "--duration", "4"],
            stdout=subprocess.PIPE, stderr=kernel_error, text=True,
        ))
        kernel_out = stack.enter_context(kernel_path.open("w", encoding="utf-8"))
        for line in kernel.stdout:
            kernel_out.write(line)
            entry = json.loads(line)
            if entry["type"] == "kernel_ready":
                assert entry["active"], "syscalls did not attach"
                break
        else:
            raise RuntimeError("kernel startup incomplete")

        proc_out = stack.enter_context(proc_path.open("w", encoding="utf-8"))
        proc = track(stack, subprocess.Popen(
            [traceos, "profile", "--pid", str(pid), "--interval-ms", "100", "--duration", "3"],
            stdout=proc_out,
        ))
        deadline = time.monotonic() + 2
        while proc_path.stat().st_size == 0:
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.02)
        work.stdin.write("200\n")
        work.stdin.flush()
        for row in kernel.stdout:
            kernel_out.write(row)
        assert kernel.wait(timeout=6) == proc.wait(timeout=6) == work.wait(timeout=6) == 0
        kernel_out.flush()
        proc_out.flush()

    report_path = results / "aggregate-joint.ndjson"
    normalized = results / "unified-joint.ndjson"
    with report_path.open("w", encoding="utf-8") as handle:
        subprocess.run([traceos, "aggregate", "--procfs", str(proc_path), "--kernel", str(kernel_path),
                        "--window-ms", "5000", "--normalized-out", str(normalized)],
                       stdout=handle, check=True, timeout=8)
    report = [json.loads(line) for line in report_path.read_text(encoding="utf-8").splitlines()]
    assert report[0]["aligned_captures"] and report[-1]["source_overlap_ns"] > 0
    rows = [row for record in report if record["type"] == "window" for row in record["entities"]]
    thread = next(row for row in rows if row["tgid"] == pid and row["tid"] == tid)
    assert thread["procfs"]["samples"] >= 1
    assert thread["syscalls"]["by_number"][str(syscall)]["completions"] == 200
    print("Live procfs and eBPF captures share clock provenance and correlate the selected worker TID.", flush=True)


if __name__ == "__main__":
    binary, workload, result_dir = sys.argv[1:]
    run(binary, workload, Path(result_dir))
