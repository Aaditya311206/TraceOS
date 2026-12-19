import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bench"))
from evidence import losses
from bench_report import change, paired, report, spread
from workloads import browser_peak_pss, checksum, save


class BenchmarkTests(unittest.TestCase):
    def test_sign_and_denominator(self):
        self.assertEqual(change(100,90,"throughput"),10)
        self.assertEqual(change(100,90,"p95_ns"),-10)
        self.assertEqual(change(100,110,"throughput"),-10)
        self.assertEqual(change(100,0,"throughput"),100)
        for a,b in [(None,0),(0,1),(1,None),(1,float("nan"))]:
            self.assertIsNone(change(a,b,"throughput"))

    def test_missing_and_invalid_pairs(self):
        def row(block, mode, value, valid=True):
            return dict(workload="worker",block=block,mode=mode,throughput=value,valid=valid,warmup=not block)
        rows = [row(0,"A",10),row(0,"B",20),row(1,"A",1),row(2,"B",2),row(3,"A",3),
                row(3,"B",4,False),row(4,"A",100),row(4,"B",95)]
        result = paired(rows,"worker","A","B","throughput")
        self.assertEqual((result["n"],result["median"],result["interval"]),(1,5,None))
        with self.assertRaises(RuntimeError):
            paired(rows+[rows[-1]],"worker","A","B","throughput")
        self.assertEqual(spread(range(8))["interval"],[0,7])
        self.assertIsNone(spread([None])["median"])

    def test_counters(self):
        f = losses(dict(emitted=90,ring_drops=10,received=88,unpaired_exits=2,state_failures=4),87)
        self.assertEqual((f["drop_fraction"],f["delivery_gap"],f["file_gap"]),(.1,2,1))
        self.assertIsNone(losses(dict(emitted=0,received=0,ring_drops=0),0)["drop_fraction"])

    def test_browser_peak_includes_last_snapshot(self):
        def snap(*values):
            tree = {i:dict(role="browser", pss=v) for i,v in enumerate(values)}
            tree["driver"] = dict(role="driver", pss=999)
            return dict(processes=tree)
        self.assertEqual(browser_peak_pss([snap(4, 3), snap(9, 2)]), 11)
        self.assertEqual(browser_peak_pss([snap(4, 3), snap(99, None), snap()]), 7)
        self.assertIsNone(browser_peak_pss([snap(), snap(None)]))

    def test_worker(self):
        value = 0
        for _ in range(12345):
            value = (value*1664525+1013904223) & 0xffffffff
        self.assertEqual(checksum(12345),value)

    def test_reproducible_report_and_exclusion(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            save(root/"manifest.json",dict(revision="test",host=False,order=[["worker",1,"B"]]))
            report(root)
            text = (root/"REPORT.md").read_bytes()
            self.assertIn(b"missing",text)
            report(root)
            self.assertEqual(text,(root/"REPORT.md").read_bytes())
            self.assertIsNone(json.loads((root/"summary.json").read_text())["worker"]["comparisons"]["B-A"]["throughput"]["median"])


if __name__=="__main__":
    unittest.main()
