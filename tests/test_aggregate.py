import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis"))
from aggregate import Histogram, aggregate
from telemetry import Capture, NS

CLOCK = {"clock": "CLOCK_MONOTONIC", "boot_id": "fixture-boot", "pid_namespace_inode": 10,
         "ticks_per_second": 100, "embedded_monotonic_offset_zero": True, "started_ns": NS}


def proc_meta():
    return dict(CLOCK, type="meta", schema=1, collector="procfs")


def kernel_meta():
    return dict(CLOCK, type="kernel_meta", schema=1, filter="tgid")


def sample(ts, index, cpu, *, pid=9, tid=0, leader=5, start=5):
    return dict(type="sample", source="procfs", scope="thread" if tid else "process", ts_ns=ts,
                pid=pid, tid=tid, process_start_ticks=leader, task_start_ticks=start,
                sample_index=index, cpu_ticks=cpu, rss_bytes=None)


def kernel(ts, event="syscall", family="syscalls", **overrides):
    return (dict(type="kernel_event", source="ebpf", family=family, event=event, ts_ns=ts, tgid=9,
                 tid=11, task_start_ns=90_000_100, duration_ns=256, syscall=10, errno=0, cpu=1)
            | overrides)


def end(ts, source="procfs"):
    return dict(type="end" if source == "procfs" else "kernel_end", ts_ns=ts, reason="duration")


def ksetup(family="syscalls", active=True):
    return [kernel_meta(), dict(type="kernel_target", tgid=9, tid=0, process_start_ticks=5),
            dict(type="kernel_family", family=family, active=active)]


def capture(rows, source="procfs", ns=10, cap=32):
    return Capture(io.BytesIO(b"".join(
        data if isinstance(data, bytes) else json.dumps(data).encode() + b"\n" for data in rows
    )), source, ns, cap)


def windows(records):
    return [record for record in records if record["type"] == "window"]


class Aggregation(unittest.TestCase):
    def test_percentiles_and_bounded_buckets(self):
        values = list(range(1024, 1224))
        hist = Histogram()
        for value in values:
            hist.add(value)
        report = hist.wire()
        self.assertEqual(report["count"], len(values))
        self.assertEqual(report["total_ns"], sum(values))
        for fraction in (50, 95, 99):
            exact = values[(len(values) * fraction + 99) // 100 - 1]
            estimates = report[f"p{fraction}"]
            self.assertLessEqual(estimates["lower_ns"], exact)
            self.assertGreaterEqual(estimates["upper_ns"], exact)
            self.assertLessEqual(estimates["upper_ns"] - estimates["lower_ns"], 128)
        small = Histogram()
        for value in (0, 1, 2, 3):
            small.add(value)
        self.assertEqual(small.wire()["p50"]["estimate_ns"], 1)
        for power in range(63):
            for subdivision in range(8):
                hist.add((1 << power) + ((1 << power) // 8) * subdivision)
        self.assertLessEqual(len(hist.bins), 512)

    def test_procfs_gaps_zero_resets_and_reuse(self):
        rows = [proc_meta(), sample(NS, 0, 8), sample(NS+10, 1, 8),
                sample(NS+20, 3, 80), sample(NS+30, 4, 70),
                dict(type="lifecycle", ts_ns=NS+40, pid=9, tid=0, process_start_ticks=5,
                     task_start_ticks=5, event="process_exit_observed"),
                sample(NS+50, 6, 100, leader=5), sample(NS+60, 6, 100, leader=99)]
        result = list(aggregate([capture(rows)], 100, 12))
        rows = windows(result)[0]["entities"]
        original = next(row for row in rows if row["process_start_ticks"] == 5)
        reused = next(row for row in rows if row["process_start_ticks"] == 99)
        self.assertEqual(original["procfs"]["counters"]["cpu_ticks"],
                         {"delta": 0, "covered_ns": 10, "intervals": 1})
        self.assertNotIn("cpu_ticks", reused["procfs"]["counters"])
        self.assertIsNone(original["tcp"])
        quality = result[-1]["window_diagnostics"]
        self.assertEqual((quality["procfs_sample_gap"], quality["counter_reset"],
                          quality["post_exit_observation"]), (1, 1, 1))
        self.assertEqual(result[-1]["inputs"][0]["status"], "incomplete")

    def test_bounded_reordering_dedup_and_loss(self):
        later = kernel(NS+30, errno=5)
        rows = ksetup() + [
            later, kernel(NS+25), later, kernel(NS+100), kernel(NS+1), b"{broken\n",
            b"x" * 8400 + b"\n", kernel(NS+110, tgid=88),
            dict(type="kernel_loss", family="syscalls", emitted=4, received=4, ring_drops=2,
                 state_failures=1, unpaired_exits=3), end(NS+200, "ebpf"),
        ]
        results = list(aggregate([capture(rows, "ebpf")], 60, 16))
        input_ = results[-1]["inputs"][0]
        self.assertEqual(input_["families"]["syscalls"]["coverage"], "degraded")
        self.assertEqual(input_["families"]["syscalls"]["loss"]["ring_drops"], 2)
        for diagnostic in ("duplicate", "too_late", "malformed", "oversized", "unmatched_identity"):
            self.assertEqual(input_["diagnostics"][diagnostic], 1)
        process = next(row for row in windows(results)[0]["entities"] if row["tid"] is None)
        self.assertEqual(process["syscalls"]["observed_completions"], 2)
        self.assertEqual(process["syscalls"]["observed_failures"], 1)

    def test_completed_kernel_capture_orders_families_and_fails_at_budget(self):
        syscall = kernel(NS+5)
        tcp = kernel(NS+300_000_000, "tcp_activity", "tcp", direction="send", srtt_ns=42,
                     socket_retransmits_total=0)
        rows = ksetup()+[tcp, syscall, syscall, end(NS+400_000_000,"ebpf")]
        ordered = capture(rows, "ebpf", ns=None, cap=2)
        self.assertEqual([e.ts_ns for e in ordered.events()], [syscall["ts_ns"],tcp["ts_ns"]])
        self.assertEqual(ordered.metrics["duplicate"], 1)
        with self.assertRaisesRegex(ValueError, "event limit"):
            list(capture(rows, "ebpf", ns=None, cap=1).events())

    def test_alignment_and_same_tick_thread_collision(self):
        p = [proc_meta(), sample(NS+5, 0, 2, tid=11, start=9), end(NS+150)]
        k = ksetup() + [kernel(NS+10), kernel(NS+20, task_start_ns=90_000_200), end(NS+100, "ebpf")]
        normalized = io.StringIO()
        reports = list(aggregate([capture(p), capture(k, "ebpf")], 300, 8, normalized))
        self.assertTrue(reports[0]["aligned_captures"])
        self.assertEqual(reports[-1]["source_overlap_ns"], 100)
        self.assertEqual(reports[-1]["window_diagnostics"]["same_tick_identity_collision"], 1)
        threads = [item for item in windows(reports)[0]["entities"] if item["tid"] == 11]
        self.assertEqual(len(threads), 2)
        self.assertTrue(any(thread["procfs"] and thread["syscalls"] for thread in threads))
        emitted = [json.loads(line) for line in normalized.getvalue().splitlines()]
        self.assertEqual([event["t_ns"] for event in emitted[1:-1]], [5, 10, 20])
        self.assertEqual(emitted[-1]["type"], "telemetry_end")
        del k[0]["boot_id"]
        with self.assertRaisesRegex(ValueError, "clock domains"):
            list(aggregate([capture(p), capture(k, "ebpf")], 300, 8))

    def test_original_bio_and_request_latency_have_independent_samples(self):
        bio = kernel(NS+19, "original_bio_complete", "block", duration_ns=15,
                     operation="write", block_status=0, attribution="original_bio_submitter")
        request = kernel(NS+16, "block_complete", "block", duration_ns=6,
                         operation="write", block_status=0, attribution="single_bio_submitter")
        for events in ([bio], [request, bio]):
            rows = ksetup("block") + events + [end(NS+20, "ebpf")]
            results = list(aggregate([capture(rows, "ebpf")], 200, 8))
            for entity in windows(results)[0]["entities"]:
                latency = entity["original_bio"]["submit_to_completion_latency"]
                self.assertEqual((latency["count"], latency["total_ns"]), (1, 15))
                if len(events) == 1:
                    self.assertIsNone(entity["block"])
                else:
                    service = entity["block"]["service_latency"]
                    self.assertEqual((service["count"], service["total_ns"]), (1, 6))

    def test_tcp_snapshots_and_missing_rtt(self):
        base = ksetup("tcp")
        events = [kernel(NS+i, "tcp_activity", "tcp", direction="send", srtt_ns=rtt,
                         socket_retransmits_total=retrans)
                  for i, (rtt, retrans) in enumerate(((10, 4), (20, 4), (None, 4), (22, 9)))]
        result = list(aggregate([capture(base+events+[end(NS+10, "ebpf")], "ebpf")], 200, 8))
        tcp = windows(result)[0]["entities"][0]["tcp"]
        self.assertEqual(tcp["max_socket_retransmit_snapshot"], 9)
        self.assertIsNone(tcp["unique_retransmit_count"])
        self.assertEqual(tcp["missing_rtt"], 1)
        self.assertEqual(tcp["srtt"]["count"], 3)
        self.assertEqual(result[-1]["inputs"][0]["families"]["tcp"]["coverage"], "unknown")

    def test_bounded_state_syscall_cardinality_and_sparse_windows(self):
        rows = ksetup()
        rows += [kernel(NS+i, tid=i+1, task_start_ns=i+100) for i in range(250)]
        rows += [kernel(NS+NS*30+i, tid=11, syscall=i) for i in range(200)]
        rows += [end(NS+NS*31, "ebpf")]
        result = list(aggregate([capture(rows, "ebpf", ns=NS, cap=10)], NS, 8))
        diagnostics = result[-1]["window_diagnostics"]
        self.assertLessEqual(diagnostics["peak_identity_states"], 8)
        self.assertLessEqual(diagnostics["peak_window_entities"], 8)
        self.assertGreater(diagnostics["entity_observations_omitted"], 0)
        self.assertGreater(result[-1]["inputs"][0]["diagnostics"]["reorder_capacity_flush"], 0)
        self.assertEqual(next(row for row in result if row["type"] == "gap")["window_count"], 29)
        summary = windows(result)[1]["entities"][0]["syscalls"]
        self.assertEqual(len(summary["by_number"]), 128)
        self.assertEqual(summary["other_syscalls"], 72)


if __name__ == "__main__":
    unittest.main()
