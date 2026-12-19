import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis"))
from report import compare, summarize

NS = 1_000_000_000


def rows():
    return [
        {
            "type": "meta", "schema": 1, "collector": "procfs", "started_ns": NS,
            "ticks_per_second": 100, "interval_ms": 1000, "workload": "build",
            "kernel": "test-fixture", "online_cpus": 4, "runnable_wait_enabled": False,
        },
        sample(1, 0, 25, 100, 9),
        sample(2, 1, 75, 160, 21),
        sample(4, 3, 10000, 140, 2000),
        sample(5, 4, 10000, 90, 1),
        {"type": "end", "ts_ns": 5 * NS, "sample_rounds": 5, "reason": "duration"},
    ]


def sample(seconds, index, cpu, rss, reads):
    return {
        "type": "sample", "scope": "process", "source": "procfs", "ts_ns": seconds * NS,
        "sample_index": index, "pid": 47, "tid": 0, "process_start_ticks": 13,
        "task_start_ticks": 13, "comm": "worker", "rss_bytes": rss, "cpu_ticks": cpu,
        "read_bytes": reads,
    }


class Reports(unittest.TestCase):
    def write(self, content):
        with tempfile.TemporaryDirectory() as folder:
            capture = Path(folder) / "data.ndjson"
            capture.write_text("".join(json.dumps(row) + "\n" for row in content), encoding="utf-8")
            return summarize(capture)

    def test_gap_reset_and_missing_telemetry(self):
        report = self.write(rows())
        process = report["processes"][0]
        self.assertEqual(process["cpu_percent_of_one_core"], 25.0)
        self.assertEqual(process["peak_sampled_rss_bytes"], 160)
        self.assertEqual(process["counters"]["read_bytes"]["delta"], 12)
        self.assertNotIn("runnable_wait_ns", process["counters"])

    def test_partial_capture(self):
        data = self.write(rows()[:-1])
        self.assertFalse(data["complete"])
        self.assertTrue(any("end marker" in item for item in data["limitations"]))

    def test_invalid_order_and_schema(self):
        data = rows()
        data[3]["ts_ns"] = 1
        with self.assertRaisesRegex(ValueError, "out of order"):
            self.write(data)
        with self.assertRaisesRegex(ValueError, "metadata"):
            self.write(data[1:])

    def test_compare_requires_equivalent_settings(self):
        baseline = self.write(rows())
        current = self.write(rows())
        outcome = compare(baseline, current)
        self.assertTrue(outcome["comparable_settings"])
        self.assertEqual(len(outcome["metric_changes"]), 2)
        self.assertTrue(all(change["difference"] == 0 for change in outcome["metric_changes"]))
        current["meta"]["workload"] = "different"
        outcome = compare(baseline, current)
        self.assertFalse(outcome["comparable_settings"])
        self.assertEqual(outcome["metric_changes"], [])


if __name__ == "__main__":
    unittest.main()
