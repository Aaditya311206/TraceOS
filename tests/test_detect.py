import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis"))
from detect import DEFAULTS, Detector, report, settings

NS = 1_000_000_000
META = {"type": "aggregate_meta", "schema": "traceos.aggregate", "version": 1, "origin_monotonic_ns": 3*NS,
        "inputs": [{"source": "procfs", "ticks_per_second": 100, "online_cpus": 2,
                    "boot_id": "test-boot", "pid_namespace_inode": 11, "workload": "equal-load"},
                   {"source": "ebpf"}]}
FOOTER = {"type": "aggregate_end", "inputs": [
    {"source": "procfs", "status": "ended_without_reported_gaps", "ended": True,
     "families": {"procfs": {"state": "observed", "coverage": None}}},
    {"source": "ebpf", "ended": True,
     "families": {family: {"state": "observed", "coverage": "no_reported_loss",
                           "loss": {"ring_drops": 0, "state_failures": 0, "unpaired_exits": 0}}
                  for family in ("scheduler", "syscalls", "block", "tcp")}},
]}


def hist(count=40, p95_ms=10, total_ns=300_000_000):
    lower = p95_ms * 1_000_000
    return {"count": count, "total_ns": total_ns,
            "p95": {"lower_ns": lower, "estimate_ns": lower + 500_000, "upper_ns": lower + 1_000_000}}


def sample(delta):
    return {"delta": delta, "covered_ns": NS, "intervals": 10}


def process(**metrics):
    return {"tgid": 37, "tid": None, "process_start_ticks": 5, **metrics}


def window(*rows, index=0, quality=None):
    return {"type": "window", "index": index, "start_ns": index*NS, "end_ns_exclusive": (index+1)*NS,
            "entities": list(rows), "quality": quality or {}}


def detector(config=None, evidence=None, footer=FOOTER):
    return Detector(settings(config), META, footer, evidence)


def all_metrics():
    return process(
        procfs={"counters": {"cpu_ticks": sample(180), "read_bytes": sample(4 * 2**20),
                             "write_bytes": sample(4 * 2**20)},
                "samples": 8, "states": {"D": 4, "S": 4}, "peak_sampled_rss_bytes": 256 * 2**20},
        scheduler={"runnable_wait": hist()},
        syscalls={"observed_completions": 20000, "observed_failures": 3, "latency": hist(),
                  "by_category": {"futex": {"latency": hist()}, "file_api": {"latency": hist()}}},
        block={"service_latency": hist(p95_ms=15)},
        tcp={"srtt": hist(p95_ms=125), "max_socket_retransmit_snapshot": 3},
    )


def observations(completed=40):
    return {"workload": {"id": "equal-load", "origin_monotonic_ns": 3*NS, "baseline": {"operations_per_s": 100},
                         "windows": [{"tgid": 37, "process_start_ticks": 5, "index": index, "observed_ns": NS,
                                      "completed": completed, "tcp_retransmit_delta": 4} for index in range(4)]}}


def categories(result):
    return {row["category"]: row for row in result}


class Detection(unittest.TestCase):
    def test_positive_rules_and_ranking(self):
        test = detector({"rss_budget_mib": 128, "io_budget_mib_per_s": 4}, observations())
        proc = all_metrics()
        thread = proc | {"tid": 38, "task_start_ticks": 12, "procfs": {
            "counters": {"voluntary_switches": sample(1200), "involuntary_switches": sample(2000)}}}
        findings = test.analyze(window(proc, thread))
        category = categories(findings)
        self.assertEqual(set(category), set(__import__("detect").RULES) - {"sustained_degradation"})
        self.assertEqual(category["context_switches"]["threads"][0]["tid"], 38)
        self.assertEqual(category["rss_budget"]["severity"]["ratio"], 2)
        self.assertEqual(category["cpu_contention"]["evidence_quality"]["grade"], "corroborated")
        self.assertEqual([row["severity"]["ratio"] for row in findings],
                         sorted((row["severity"]["ratio"] for row in findings), reverse=True))

    def test_healthy_high_cpu_high_syscalls_idle_futex(self):
        proc = process(
            procfs={"counters": {"cpu_ticks": sample(200)}},
            scheduler={"runnable_wait": hist(count=50, p95_ms=0.1, total_ns=10_000_000)},
            syscalls={"observed_completions": 15000, "latency": hist(p95_ms=0.01, total_ns=10_000_000),
                      "by_category": {"futex": {"latency": hist(p95_ms=30)}}},
            tcp={"srtt": hist(p95_ms=1), "max_socket_retransmit_snapshot": 500},
        )
        self.assertFalse(detector().analyze(window(proc)))

    def test_boundary_uses_lower_bound_and_minimum_sample_count(self):
        detections = detector()
        below = window(process(block={"service_latency": hist(count=29, p95_ms=10)}))
        self.assertNotIn("block_latency", categories(detections.analyze(below)))
        meets = window(process(block={"service_latency": hist(count=30, p95_ms=10)}))
        self.assertEqual(categories(detections.analyze(meets))["block_latency"]["severity"]["ratio"], 1)
        straddles = window(process(block={"service_latency": hist(count=40, p95_ms=9.9)}))
        self.assertNotIn("block_latency", categories(detections.analyze(straddles)))

    def test_event_loss_downgrades_only_affected_domain(self):
        footer = json.loads(json.dumps(FOOTER))
        losses = footer["inputs"][1]["families"]["scheduler"]
        losses["coverage"] = "degraded"
        losses["loss"]["ring_drops"] = 10
        findings = categories(detector(footer=footer).analyze(window(all_metrics())))
        self.assertEqual(findings["scheduler_wait"]["evidence_quality"]["grade"], "limited")
        self.assertEqual(findings["cpu_contention"]["evidence_quality"]["grade"], "limited")
        self.assertEqual(findings["block_latency"]["evidence_quality"]["grade"], "measured")
        self.assertIn("ring_drops=10", str(findings["scheduler_wait"]["evidence_quality"]))

    def test_unavailable_and_measured_zero(self):
        model = detector()
        self.assertFalse(model.analyze(window(process())))
        self.assertIn("insufficient:slow_syscall", model.counts)
        zero = process(syscalls={"observed_completions": 0, "latency": hist(count=0, total_ns=0)})
        self.assertFalse(model.analyze(window(zero)))
        self.assertEqual(model.counts["insufficient:syscall_frequency"], 1)

    def test_sustained_with_window_gap_and_workload_guard(self):
        a = detector(evidence=observations())
        p = all_metrics()
        for i in (0, 2, 3):
            self.assertNotIn("sustained_degradation", categories(a.analyze(window(p, index=i))))
        b = detector(evidence=observations())
        for i in range(3):
            found = categories(b.analyze(window(p, index=i)))
        self.assertIn("sustained_degradation", found)
        wrong = observations()
        wrong["workload"]["id"] = "different-workload"
        c = detector(evidence=wrong)
        self.assertNotIn("tcp_retransmissions", categories(c.analyze(window(p))))

    def test_process_affinity_matched_to_exact_lifetime_and_clock(self):
        p = all_metrics()
        p["procfs"]["counters"]["cpu_ticks"] = sample(95)
        self.assertNotIn("cpu_contention", categories(detector().analyze(window(p))))
        evidence = {"cpu_contexts": [{"tgid": 37, "process_start_ticks": 5, "boot_id": "test-boot",
                                     "pid_namespace_inode": 11, "measured_ns": 3*NS+1,
                                     "affinity_cpus": 1, "cgroup_quota_cores": None}]}
        self.assertIn("cpu_contention", categories(detector(evidence=evidence).analyze(window(p))))
        evidence["cpu_contexts"][0]["process_start_ticks"] += 1
        self.assertNotIn("cpu_contention", categories(detector(evidence=evidence).analyze(window(p))))

    def test_input_requires_footer_and_valid_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "agg.ndjson"
            file.write_text(json.dumps(META) + "\n")
            with self.assertRaisesRegex(ValueError, "footer missing"):
                list(report(file, DEFAULTS))
            file.write_text("".join(json.dumps(row)+"\n" for row in (META, window(all_metrics()), FOOTER)))
            entries = list(report(file, DEFAULTS))
            self.assertEqual(entries[0]["schema"], "traceos.detection")
            self.assertEqual(entries[-1]["type"], "detection_end")
        for thresholds in ({"minimum_latency_samples": 0}, {"new": 1}, {"cpu_utilization": float("nan")}):
            with self.assertRaises(ValueError):
                settings(thresholds)


if __name__ == "__main__":
    unittest.main()
