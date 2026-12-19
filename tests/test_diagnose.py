import copy
import io
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis"))
from diagnose import diagnose, diagnostic_settings
from test_detect import FOOTER, META, NS, hist, observations, process, sample, window


def thread(tid=38, **metrics):
    return process(**metrics) | {"tid": tid, "task_start_ticks": 15, "task_start_ns": None}


def calls(**categories):
    return {"latency": hist(total_ns=500_000_000), "observed_completions": 20000,
            "by_category": {key: {"latency": value} for key, value in categories.items()}}


def scheduler():
    return {"runnable_wait": hist(), "on_cpu": hist(total_ns=600_000_000)}


class Correlation(unittest.TestCase):
    def setUp(self):
        self.meta, self.end = copy.deepcopy(META), copy.deepcopy(FOOTER)
        self.meta.update(window_ns=NS, aligned_captures=True)
        for source in self.meta["inputs"]:
            source.update(boot_id="test-boot", pid_namespace_inode=11, ticks_per_second=100, starts_at_ns=3*NS)
        self.end.update(schema="traceos.aggregate", version=1, source_overlap_ns=2*NS)
        for source in self.end["inputs"]:
            source["end_ns"] = 5*NS
        self.evidence = {}
        self.config = {}
        self.block = {"service_latency": hist(p95_ms=15)}
        self.tcp = {"srtt": hist(p95_ms=150), "max_socket_retransmit_snapshot": 999}

    def records(self, *windows):
        data = [self.meta, *windows, self.end]
        stream = io.BytesIO(b"\n".join(json.dumps(r).encode() for r in data))
        return list(diagnose(stream, diagnostic_settings(self.config), self.evidence))

    def ranked(self, *entities):
        return [r for r in self.records(window(*entities)) if r["type"] == "process_diagnosis"]

    def causes(self, *entities):
        return [c["cause"] for result in self.ranked(*entities) for c in result["ranked_causes"]]

    def app(self, completed=40):
        self.evidence = observations(completed)
        self.evidence["workload"].update(boot_id="test-boot", pid_namespace_inode=11)

    def test_single_scheduler_cause_and_graph(self):
        result, = self.ranked(thread(scheduler=scheduler()))
        case, = result["cases"]
        self.assertEqual([c["cause"] for c in case["ranked_causes"]], ["scheduling_delay"])
        nodes = {n["id"]: n for n in case["graph"]["nodes"]}
        for edge in case["graph"]["edges"]:
            self.assertIn(edge["source"], nodes)
            self.assertIn(edge["target"], nodes)
        self.assertEqual(nodes["scheduler.on_cpu_elapsed"]["value"], 600_000_000)
        self.assertEqual(case["ranked_causes"][0]["independent_domains"], ["scheduler"])
        self.assertEqual(case["status"], "ranked_hypotheses")

    def test_simultaneous_ranking_stability(self):
        row = thread(block=self.block, tcp=self.tcp,
                     syscalls=calls(file_api=hist(), socket_api=hist()))
        other = thread(39, scheduler=scheduler())
        a, = self.ranked(row, other)
        b, = self.ranked(other, row)
        self.assertEqual(a, b)
        self.assertEqual([c["cause"] for c in a["ranked_causes"]],
                         ["network_wait", "storage_wait", "kernel_interaction", "scheduling_delay"])
        self.assertEqual(len(a["cases"]), 2)

    def test_single_family_loss_demotes_only_dependent_candidates(self):
        f = self.end["inputs"][1]["families"]["block"]
        f.update(coverage="degraded")
        f["loss"]["ring_drops"] = 11
        row = thread(block=self.block, scheduler=scheduler(), syscalls=calls(file_api=hist()))
        result, = self.ranked(row)
        case, = result["cases"]
        candidates = {c["cause"]: c for c in case["ranked_causes"]}
        self.assertEqual(candidates["storage_wait"]["tier"], "tentative")
        self.assertIn("ring_drops=11", str(candidates["storage_wait"]["quality_issues"]))
        self.assertEqual(candidates["scheduling_delay"]["tier"], "measured_pattern")

    def test_conflict_from_normal_throughput_and_kernel_sleep(self):
        self.app(100)
        result, = self.ranked(thread(scheduler=scheduler(), syscalls=calls(futex=hist())))
        case, = result["cases"]
        self.assertEqual(result["status"], "insufficient_evidence")
        kernel = next(c for c in case["ranked_causes"] if c["cause"] == "kernel_interaction")
        self.assertEqual(kernel["contradictory"], ["comparison.throughput", "syscalls.futex_share_of_elapsed"])
        self.assertEqual(kernel["tier"], "tentative")

    def test_missing_healthy_and_undersampled(self):
        self.assertFalse(self.causes(thread()))
        self.assertFalse(self.causes(thread(scheduler={"runnable_wait": hist(p95_ms=.01)})))
        self.assertFalse(self.causes(thread(block=self.block, tcp=self.tcp)))
        self.assertFalse(self.causes(thread(block={"service_latency": hist(count=2, p95_ms=200)},
                                           syscalls={"by_category": {"file_api": {"latency": hist()}}})))

    def test_threads_pids_generations_and_windows_stay_separate(self):
        io = thread(block=self.block)
        file_api = thread(syscalls={"by_category": {"file_api": {"latency": hist()}}})
        for difference in ({"tgid": 99}, {"tid": 39}, {"process_start_ticks": 4}, {"task_start_ticks": 16}):
            self.assertNotIn("storage_wait", self.causes(io, file_api | difference))
        records = self.records(window(io), window(file_api, index=1))
        self.assertFalse(any(r.get("ranked_causes") for r in records))
        collision = self.records(window(io | file_api | {"block": self.block}, quality={"same_tick_identity_collision": 1}))
        self.assertEqual(collision[-1]["status"], "insufficient_evidence")

    def test_cross_clock_and_nonoverlap_rejected(self):
        self.app()
        row = thread(block=self.block)
        self.assertIn("storage_wait", self.causes(row))
        for field, value in (("boot_id", "other"), ("pid_namespace_inode", 12), ("ticks_per_second", 99),
                             ("starts_at_ns", 4*NS), ("starts_at_ns", 3*NS+1)):
            old = self.meta["inputs"][1][field]
            self.meta["inputs"][1][field] = value
            self.assertNotIn("storage_wait", self.causes(row))
            self.meta["inputs"][1][field] = old
        self.meta["aligned_captures"] = False
        self.assertNotIn("storage_wait", self.causes(row))

    def test_external_latency_stands_alone_and_validates_generation_clock_and_count(self):
        self.app()
        ds = self.evidence["workload"]
        ds["baseline"] = {"latency_p95_ns": 500, "latency_samples": 60}
        item = ds["windows"][0]
        item.update(latency_p95_ns=900, latency_samples=60)
        row = thread(syscalls={"by_category": {"futex": {"latency": hist()}}})
        self.assertEqual(self.causes(row), ["synchronization_wait"])
        for obj, key, bad in ((ds, "boot_id", "different"), (ds, "origin_monotonic_ns", 0),
                              (item, "latency_samples", 2), (item, "process_start_ticks", 8),
                              (item, "observed_ns", 10), (ds["baseline"], "latency_samples", 2)):
            old = obj[key]
            obj[key] = bad
            self.assertFalse(self.causes(row))
            obj[key] = old

    def test_resource_budget_and_cpu_capacity_require_corroboration(self):
        self.config["rss_budget_mib"] = 25
        proc = process(procfs={"peak_sampled_rss_bytes": 30*2**20, "counters": {"cpu_ticks": sample(95)}})
        row = thread(scheduler=scheduler())
        self.assertEqual(self.causes(proc, row), ["scheduling_delay"])
        self.app()
        self.evidence["cpu_contexts"] = [dict(tgid=37, process_start_ticks=5, boot_id="test-boot",
                                              pid_namespace_inode=11, measured_ns=3*NS+5, affinity_cpus=1)]
        causes = self.causes(proc, row)
        self.assertEqual(causes[0], "cpu_contention")
        self.assertIn("resource_saturation", causes)
        snap, = self.evidence["cpu_contexts"]
        self.evidence["cpu_contexts"].append(snap | {"affinity_cpus": 2})
        self.assertNotIn("cpu_contention", self.causes(proc, row))

    def test_unique_retransmit_delta_and_thread_state(self):
        row = thread(tcp=self.tcp, block=self.block, procfs={"samples": 10, "states": {"D": 4, "R": 6}})
        self.assertEqual(self.causes(row), ["storage_wait"])
        self.app()
        # No workload performance baseline, but an independently measured positive socket delta.
        self.evidence["workload"]["baseline"] = {}
        self.assertIn("network_wait", self.causes(row))
        self.evidence["workload"]["windows"][0]["tcp_retransmit_delta"] = 0
        self.assertNotIn("network_wait", self.causes(row))

    def test_malformed_footer_and_windows(self):
        with self.assertRaises(ValueError):
            self.records(window(thread(), index=2))
        self.end["type"] = "bad"
        with self.assertRaises(ValueError):
            self.records(window(thread()))


if __name__ == "__main__":
    unittest.main()

