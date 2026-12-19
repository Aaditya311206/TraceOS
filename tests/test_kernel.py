"""Exercise the application's actual BPF hooks against controlled workloads."""

import json
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

TRACEOS, WORKLOAD, result_dir = sys.argv[1:]
RESULTS = Path(result_dir)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def workload(stack):
    process = subprocess.Popen(
        [WORKLOAD], text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    )
    stack.callback(stop, process)
    pid, tid, number = map(int, process.stdout.readline().split())
    assert pid == process.pid and tid != pid
    return process, pid, tid, number


def start(process, count):
    process.stdin.write(f"{count}\n")
    process.stdin.flush()


def completed(process):
    out, _ = process.communicate(timeout=18)
    assert process.returncode == 0, f"workload exited {process.returncode}"
    return out


def run_capture(name, family, count=200, thread_only=False, pressure=False, terminate=False):
    with ExitStack() as stack:
        subject, pid, tid, number = workload(stack)
        background, excluded_pid, _, _ = workload(stack)
        duration = 8 if pressure or terminate else 3
        command = ["sudo", "-n", "--", TRACEOS, "kernel", "--family", family,
                   "--pid", str(pid), "--duration", str(duration)]
        if thread_only:
            command.extend(["--tid", str(tid)])
        with (RESULTS / f"{name}.stderr").open("w", encoding="utf-8") as errors:
            profiler = subprocess.Popen(command, text=True, stdout=subprocess.PIPE, stderr=errors)
            stack.callback(stop, profiler)
            with (RESULTS / f"{name}.ndjson").open("w", encoding="utf-8") as capture:
                headers = []
                while line := profiler.stdout.readline():
                    capture.write(line)
                    capture.flush()
                    entry = json.loads(line)
                    headers.append(entry)
                    if entry["type"] == "kernel_ready":
                        break
                assert headers and headers[-1]["type"] == "kernel_ready" and headers[-1]["active"], (
                    f"{family} failed to activate; see {name}.stderr")
                start(subject, count)
                start(background, 200)
                if pressure:
                    # During pressure testing, an unread pipe stalls the consumer.
                    workload_result = completed(subject)
                if terminate:
                    tracer_pid = headers[-1]["collector_pid"]
                    assert isinstance(tracer_pid, int) and tracer_pid > 1

                    def finish_and_signal():
                        result = completed(subject)
                        subprocess.run(
                            ["sudo", "-n", "kill", "-TERM", str(tracer_pid)], check=True, timeout=5,
                        )
                        return result

                    with ThreadPoolExecutor(max_workers=1) as executor:
                        signaller = executor.submit(finish_and_signal)
                        remaining, _ = profiler.communicate(timeout=20)
                        workload_result = signaller.result()
                else:
                    remaining, _ = profiler.communicate(timeout=20)
                capture.write(remaining)
                assert profiler.returncode == 0, f"collector exited {profiler.returncode}"
                if not pressure and not terminate:
                    workload_result = completed(subject)
                completed(background)
        records = headers + [json.loads(line) for line in remaining.splitlines()]
        expected_end = {"type": "kernel_end", "reason": "signal" if terminate else "duration", "error": 0}
        assert {key: records[-1][key] for key in expected_end} == expected_end
        assert records[-1]["ts_ns"] >= headers[0]["started_ns"]
        events = [r for r in records if r["type"] == "kernel_event"]
        assert events and {r["tgid"] for r in events} == {pid} and pid != excluded_pid
        assert all(r["ts_ns"] > 0 and r["task_start_ns"] > 0 for r in events)
        if thread_only:
            assert {r["tid"] for r in events} == {tid}
        stats, = [r for r in records if r["type"] == "kernel_loss"]
        assert stats["emitted"] == stats["received"] == len(events)
        assert stats["state_failures"] == 0
        assert stats["ring_drops"] > 0 if pressure else stats["ring_drops"] == 0

        totals = {r['syscall']: r for r in records if r['type'] == 'kernel_syscall_summary'}
        if family == 'syscalls':
            assert totals[number]['observed_completions'] == sum(r['syscall'] == number for r in events)
        probes = {r["hook"]: r for r in headers if r["type"] == "kernel_probe"}
        ids = {r["program_id"] for r in probes.values() if r["attached"]}
        assert ids and 0 not in ids
        # Verify the exact program IDs from this session have been released.
        deadline = time.monotonic() + 5
        while True:
            remaining_programs = json.loads(subprocess.check_output(
                ["sudo", "-n", "bpftool", "-j", "prog", "show"], text=True, timeout=5,
            ))
            if not ids.intersection(program["id"] for program in remaining_programs):
                break
            assert time.monotonic() < deadline, "collector programs remained loaded after exit"
            time.sleep(0.1)
        for probe in probes.values():
            print(f"{name} {probe['hook']}: {'attached' if probe['attached'] else 'unavailable'}", flush=True)
        return events, stats, probes, workload_result, number


def scheduler_check():
    events, _, probes, result, _ = run_capture("scheduler", "scheduler")
    assert probes["sched_switch"]["attached"]
    assert any(event["event"] == "on_cpu" and event["duration_ns"] > 0 for event in events)
    if probes["sched_wakeup"]["attached"]:
        assert any(event["event"] == "wake" and event["detail"] == 0 for event in events)
        assert any(event["event"] == "runnable" and event["detail"] == 1 and event["duration_ns"] > 0
                   for event in events)
    if probes["sched_wakeup_new"]["attached"]:
        assert any(event["event"] == "wake" and event["detail"] == 1 for event in events)
    if probes["sched_migrate_task"]["attached"] and "migration=1" in result:
        assert any(event["event"] == "migrate" for event in events)
    else:
        print("scheduler migration: live migration assertion skipped (hook or CPU pair unavailable)")
    if probes["sched_process_exit"]["attached"]:
        assert any(event["event"] == "task_exit" for event in events)
    print("scheduler: interval, hook-specific activity, filtering and release checks passed")


def syscall_check(thread_only):
    name = "syscalls-tid" if thread_only else "syscalls-tgid"
    events, stats, probes, _, number = run_capture(name, "syscalls", thread_only=thread_only)
    assert probes["sys_enter"]["attached"] and probes["sys_exit"]["attached"]
    calls = [event for event in events if event["syscall"] == number]
    assert len(calls) == (200 if thread_only else 400), f"observed {len(calls)} getppid syscalls"
    assert all(event["errno"] == 0 and event["duration_ns"] > 0 for event in calls)
    if not thread_only:
        assert len({event["tid"] for event in calls}) == 2
    assert stats["syscall_entries"] >= len(events)
    assert any(event["errno"] == 9 for event in events)
    assert any(event["category"] == "futex" and event["duration_ns"] > 0 for event in events)
    assert {"file_api", "socket_api"} <= {event["category"] for event in events}
    print(f"{name}: frequency, latency, failure, API classifications, filtering and release checks passed")


def signal_cleanup():
    run_capture("signal-cleanup", "syscalls", terminate=True)
    print("signal-cleanup: SIGTERM drained the ring and released the attached programs")


def ring_pressure():
    _, stats, _, _, _ = run_capture("ring-pressure", "syscalls", count=120_000, pressure=True)
    print(f"ring-pressure: observed {stats['ring_drops']} ring drops; retained {stats['received']} records")


def main():
    checks = (
        ("scheduler", scheduler_check),
        ("syscalls-tgid", lambda: syscall_check(False)),
        ("syscalls-tid", lambda: syscall_check(True)),
        ("signal-cleanup", signal_cleanup),
        ("ring-pressure", ring_pressure),
    )
    failures = []
    for label, check in checks:
        try:
            check()
        except (AssertionError, OSError, ValueError, subprocess.SubprocessError):
            failures.append(label)
            traceback.print_exc()
    if failures:
        raise SystemExit("Kernel checks failed: " + ", ".join(failures))


if __name__ == "__main__":
    main()
