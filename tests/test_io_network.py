"""Try each independent family, retain evidence, and measure loss without an induced stall."""

import json
import subprocess
import sys
import time
import traceback
from contextlib import ExitStack
from pathlib import Path

TRACEOS, results = sys.argv[1:3]
BLOCK_ONLY = sys.argv[3:] == ["--block-only"]
if sys.argv[3:] not in ([], ["--block-only"]):
    raise SystemExit("Unknown verification argument")
RESULTS = Path(results)
WORKLOAD = Path(__file__).with_name("io_network_workload.py")
LOSS_KEYS = ("emitted", "received", "ring_drops", "state_failures", "unpaired_exits")


def terminate_test_child(process):
    if process.poll() is None:
        try:
            process.terminate()
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        except ProcessLookupError:
            pass


def verify_release(hooks):
    ids = {hook["program_id"] for hook in hooks if hook["attached"]}
    assert ids and 0 not in ids
    deadline = time.monotonic() + 5
    while True:
        programs = json.loads(subprocess.check_output(
            ["sudo", "-n", "bpftool", "-j", "prog", "show"], text=True, timeout=5,
        ))
        if not ids.intersection(p["id"] for p in programs):
            return
        assert time.monotonic() < deadline, "probe program IDs remained loaded"
        time.sleep(0.1)


def verify_family(name, family, workload_name):
    with ExitStack() as stack:
        run = []
        io_evidence = []
        workload_errors = stack.enter_context((RESULTS / f"{name}.workload.stderr").open("w", encoding="utf-8"))
        for _ in range(2):
            process = subprocess.Popen([sys.executable, "-B", str(WORKLOAD), workload_name],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=workload_errors,
                                       text=True)
            stack.callback(terminate_test_child, process)
            header = process.stdout.readline().strip()
            if header.startswith("IO_METADATA "):
                io_evidence.append({"pid": process.pid, "metadata": json.loads(header.removeprefix("IO_METADATA "))})
                header = process.stdout.readline().strip()
            if header.startswith("WORKLOAD_UNAVAILABLE "):
                raise RuntimeError(header)
            assert header == f"READY {process.pid}", f"invalid workload status: {header}"
            run.append(process)

        if io_evidence:
            (RESULTS / f"{name}.device.json").write_text(json.dumps(io_evidence, indent=2) + "\n",
                                                         encoding="utf-8")
        capture_name = RESULTS / f"{name}.ndjson"
        stderr = stack.enter_context((RESULTS / f"{name}.stderr").open("w", encoding="utf-8"))
        output = stack.enter_context(capture_name.open("w", encoding="utf-8"))
        profiler = subprocess.Popen(
            ["sudo", "-n", "--", TRACEOS, "kernel", "--pid", str(run[0].pid),
             "--family", family, "--duration", "5"],
            stdout=subprocess.PIPE, stderr=stderr, text=True,
        )
        stack.callback(terminate_test_child, profiler)
        active = False
        while line := profiler.stdout.readline():
            output.write(line)
            output.flush()
            record = json.loads(line)
            if record["type"] == "kernel_ready":
                active = record["active"]
                break
        if not active:
            rest, _ = profiler.communicate(timeout=8)
            output.write(rest)
            raise RuntimeError(f"{family} did not activate; see {name}.stderr")

        for process in run:
            process.stdin.write("go\n")
            process.stdin.flush()
        # Read continuously; unlike the explicit pressure test, there is no intentional pipe stall.
        for line in profiler.stdout:
            output.write(line)
        profiler.wait(timeout=15)
        output.flush()
        assert profiler.returncode == 0, f"{family} exited {profiler.returncode}"
        for index, process in enumerate(run):
            observed, _ = process.communicate(timeout=8)
            lines = observed.splitlines()
            assert process.returncode == 0 and lines and lines[-1] == "DONE", observed
            if workload_name == "block":
                result, = [json.loads(line.removeprefix("IO_RESULT "))
                           for line in lines if line.startswith("IO_RESULT ")]
                io_evidence[index]["measurement"] = result
        if workload_name == "block":
            (RESULTS / f"{name}.device.json").write_text(json.dumps(io_evidence, indent=2) + "\n",
                                                         encoding="utf-8")
            evidence = io_evidence[0]
            meta, result = evidence["metadata"], evidence["measurement"]
            print(f"{name}: native device evidence for PID {evidence['pid']}: {meta['filesystem']} "
                  f"{meta['source']} {meta['device']} alignment={meta['alignment']} "
                  f"device_delta={result['device_delta']} task_delta={result['task_delta']}", flush=True)
            assert meta["o_direct_verified"] and meta["filesystem"] in ("ext4", "xfs")
            assert meta["read_buffer_mod_alignment"] == meta["write_buffer_mod_alignment"] == 0
            assert result["data_verified"] and result["read_calls"] == result["write_calls"] == 64
            assert result["read_return_bytes"] == result["write_return_bytes"] == 64 * meta["alignment"]
            assert all(result["device_delta"][key] > 0 for key in (
                "reads_completed", "writes_completed", "sectors_read", "sectors_written",
            )), "device counters did not prove actual read/write requests"
        records = [json.loads(line) for line in capture_name.read_text(encoding="utf-8").splitlines()]
        assert records[-1]["type"] == "kernel_end" and records[-1]["error"] == 0
        hooks = [r for r in records if r["type"] == "kernel_probe"]
        events = [r for r in records if r["type"] == "kernel_event"]
        verify_release(hooks)
        if family == "tcp":
            assert all(h["attached"] for h in hooks if h["hook"] != "block_rq_requeue")
        diagnostics = [record for record in records if record["type"] == "kernel_block_diagnostics"]
        if diagnostics:
            print(f"{name}: {json.dumps(diagnostics[0], sort_keys=True)}", flush=True)
        assert events, f"{family} emitted no events for target {run[0].pid}"
        actual_tgids = {r["tgid"] for r in events}
        assert actual_tgids == {run[0].pid}, f"expected only {run[0].pid}; received {sorted(actual_tgids)}"
        assert all(r["ts_ns"] > 0 and r["task_start_ns"] > 0 for r in events)

        if family == "block":
            assert {"submit_bio", "bio_endio", "block_bio_queue", "block_rq_issue",
                    "block_rq_complete"} <= {h["hook"] for h in hooks if h["attached"]}
            stats, = diagnostics
            assert stats["complete_identity_mismatch"] == 0
            assert all(stats[key] > 0 for key in (
                "submit_selected", "submit_saved", "queue_matched", "issue_paired", "complete_paired",
            ))
            for event in ("block_issue", "block_complete"):
                assert {"read", "write"} <= {r["operation"] for r in events if r["event"] == event}
            complete = [r for r in events if r["event"] == "block_complete"]
            assert stats["latency_available"] and stats["observed_completions"] == len(complete)
            assert all(r["attribution"] == "single_bio_submitter" and r["duration_ns"] > 0 and
                       r["block_status"] == 0 for r in complete)
            attached = {h["hook"] for h in hooks if h["attached"]}
            if {"bio_init", "bio_uninit", "bio_put", "block_bio_complete"} <= attached:
                original = [r for r in events if r["event"] == "original_bio_complete"]
                assert stats["observed_original_bio_completions"] == len(original) == 128
                assert all(r["attribution"] == "original_bio_submitter" and r["duration_ns"] > 0 and
                           r["block_status"] == 0 and r["tid"] == run[0].pid for r in original)
                assert sum(r["operation"] == "read" for r in original) == 64
                assert sum(r["operation"] == "write" for r in original) == 64
            if stats["descendant_complete_paired"]:
                assert stats["clone_linked"] > 0
                assert stats["descendant_complete_paired"] <= stats["complete_paired"]
                assert sum(r["operation"] == "read" for r in complete) == 64
                assert sum(r["operation"] == "write" for r in complete) == 64
        if family == "tcp":
            assert {"tcp_sendmsg", "tcp_recvmsg"} == {h["hook"] for h in hooks}
            assert {r["direction"] for r in events} == {"send", "receive"}
            assert any(r["srtt_ns"] is not None and r["srtt_ns"] > 0 for r in events)
            assert all(r["socket_retransmits_total"] >= 0 for r in events)

        summaries = [r for r in records if r["type"] == "kernel_loss"]
        assert summaries and sum(row["received"] for row in summaries) == len(events)
        if family == "block":
            loss, = summaries
            assert loss["family"] == "block" and loss["ring_drops"] == loss["state_failures"] == 0
        if family == "all":
            assert {"scheduler", "syscalls"} <= {r["family"] for r in summaries}
        assert all(row["emitted"] == row["received"] for row in summaries)
        print(f"{name}: {len(events)} events; filtering and program release verified", flush=True)
        for row in summaries:
            print(f"  {row['family']}: " + ", ".join(f"{key}={row[key]}" for key in LOSS_KEYS), flush=True)
        return [{"family": row["family"], **{key: row[key] for key in LOSS_KEYS}} for row in summaries]


def main():
    cases = (
        ("block-direct", "block", "block"),
        ("tcp-loopback", "tcp", "tcp"),
        ("representative-guest-io", "all", "block"),
        ("representative-loopback", "all", "tcp"),
    )
    if BLOCK_ONLY:
        cases = cases[:1]
    failures = []
    saved = {}
    for name, family, workload_name in cases:
        try:
            saved[name] = verify_family(name, family, workload_name)
        except (AssertionError, ValueError, KeyError, OSError, RuntimeError, subprocess.SubprocessError):
            failures.append(name)
            traceback.print_exc()
    (RESULTS / "loss-measurements.json").write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
    if failures:
        raise SystemExit("Checks without successful runtime evidence: " + ", ".join(failures))


if __name__ == "__main__":
    main()
