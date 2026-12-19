"""Deterministic fixtures, separate from the measured benchmark and archived replays."""
from pathlib import Path
import json
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"analysis"))
from aggregate import Histogram
from regression import compare_paths, compare_series, sign_inference
from run_metrics import Metrics, NS, app_metrics, point

CONFIG = dict(workload="fixture", parameters={"bytes":128}, condition="fixture", role="worker",
              primary="throughput_ops_s", profile={"window_ms":1000},independent_pairs=True)
ENV = dict(kernel="fixture",arch="fixture",affinity=[0],online_cpus=1,memory_bytes=2**30,cpu_limit="unlimited")


def run(label, i, throughput, warmup=False):
    metrics = {} if throughput is None else {"throughput_ops_s":point(throughput,50,"application",quality="measured")}
    return dict(id=label+str(i),sha256=label+str(i),pair=str(i),warmup=warmup,environment=ENV.copy(),
                coverage=[],inputs=[],spans_ns={"ebpf":[0,NS]},target={"tgid":i+1,"process_start_ticks":2},
                application_inside_capture=throughput is not None,application_interval_ns=[0,NS],
                metrics=metrics,window_issues=[],families={"scheduler":True,"syscalls":True},findings={},causes={})


def sides(a,b):
    return ([run("a",i,v) for i,v in enumerate(a)],[run("b",i,v) for i,v in enumerate(b)])


def compare(a,b):
    return compare_series(CONFIG,CONFIG,a,b)


def evidence(r,key,family,metric,value,rank=1):
    w = dict(start_monotonic_ns=0,end_monotonic_ns_exclusive=NS)
    r["metrics"][metric]=point(value,50,family,quality="measured")
    r["causes"][key]=dict(rank=rank,thread={"tid":2},window=w,facts=[],
                          witness=dict(tier="measured_pattern",contradictory=[],missing=["application span"],
                                       alternative="Other work",investigate="Inspect timing"))
    r["findings"][key]=dict(severity={"ratio":value},evidence_quality={"grade":"measured"})


class Regression(unittest.TestCase):
    def test_paired_regression_improvement_and_ties(self):
        for current,outcome in ((50,"supported_regression"),(200,"supported_improvement"),(100,"observed_unchanged")):
            r=compare(*sides([100]*8,[current]*8))
            self.assertEqual(r["application_result"],outcome)
            if current!=100:
                self.assertEqual(r["inference"]["p_value"],2/256)
                self.assertEqual(r["inference"]["median_change_interval_95"],[current-100]*2)

    def test_warmups_zero_baseline_and_uncertainty(self):
        a,b=sides([0]*3,[10]*3)
        a.append(run("a",99,10000,True))
        r=compare(a,b)
        change=next(x for x in r["metric_changes"] if x["metric"]=="throughput_ops_s")
        self.assertIsNone(change["percent_change"])
        self.assertEqual(change["difference"],10)
        self.assertEqual(change["baseline"]["n"],3)
        self.assertEqual(r["inference"]["status"],"insufficient_non_tied_pairs")

    def test_missing_and_different_measurements(self):
        a,b=sides([100,100],[90,None])
        r=compare(a,b)
        self.assertEqual(r["application_result"],"insufficient_application_evidence")
        b[0]["environment"]["affinity"]=[1]
        r=compare(a,b)
        self.assertEqual(r["application_result"],"incompatible")
        self.assertTrue(all(x["difference"] is None for x in r["metric_changes"]))
        r=compare_series(CONFIG,dict(CONFIG,parameters={"bytes":129}),a,b)
        self.assertIn("Different parameters",r["incompatibilities"])

    def test_pair_identity_and_pseudoreplication(self):
        a,b=sides([1,1],[2,2])
        b[1]["pair"]="different"
        with self.assertRaisesRegex(ValueError,"matched"):
            compare(a,b)
        b[1]["pair"]="1"
        b[1]["sha256"]=a[1]["sha256"]
        with self.assertRaisesRegex(ValueError,"duplicate"):
            compare(a,b)

    def test_large_variability_weak_and_unpaired_evidence(self):
        a,b=sides([100]*8,[10,190]*4)
        r=compare(a,b)
        self.assertEqual(r["inference"]["p_value"],1)
        self.assertIn("high run-to-run variability",next(x for x in r["metric_changes"] if x["metric"]=="throughput_ops_s")["flags"])
        cfg=dict(CONFIG,independent_pairs=False)
        self.assertEqual(compare_series(cfg,cfg,a,b)["inference"]["status"],"descriptive_only")
        self.assertEqual(sign_inference([0]*100+[3]*5)["status"],"insufficient_non_tied_pairs")

    def test_multiple_mechanisms_changed_rank_and_resolution(self):
        a,b=sides([100]*8,[50]*8)
        for r in a+b:
            r["metrics"]["scheduling_p95_ns"]=point(9,50,"scheduler",quality="measured")
            r["metrics"]["runnable_wait_per_s"]=point(10,50,"scheduler",quality="measured")
        for r in a:
            evidence(r,"kernel_interaction","syscalls","syscalls_s",20)
        for r in b:
            evidence(r,"scheduling_delay","scheduler","runnable_wait_per_s",50)
            evidence(r,"kernel_interaction","syscalls","syscalls_s",30,2)
        out=compare(a,b)
        self.assertEqual([e["candidate"] for e in out["plausible_explanations"]],["scheduling_delay","kernel_interaction"])
        self.assertEqual({x["name"]:x["change"] for x in out["ranked_explanation_changes"]},
                         {"scheduling_delay":"newly_observed","kernel_interaction":"rank_changed"})
        self.assertIn("worsened",[x["change"] for x in out["finding_changes"]])
        self.assertIn("resolved_in_observed_runs",[x["change"] for x in compare(b,a)["ranked_explanation_changes"]])

    def test_loss_missing_overlap_and_unchanged_kernel_measurement(self):
        a,b=sides([100],[50])
        for r in a+b:
            evidence(r,"scheduling_delay","scheduler","runnable_wait_per_s",10)
        self.assertFalse(compare(a,b)["plausible_explanations"])
        b[0]["metrics"]["runnable_wait_per_s"].update(value=50,quality="limited")
        self.assertFalse(compare(a,b)["plausible_explanations"])
        b[0]["metrics"]["runnable_wait_per_s"]["quality"]="measured"
        b[0]["application_interval_ns"]=[NS,2*NS]
        self.assertFalse(compare(a,b)["plausible_explanations"])
        b[0]["application_interval_ns"]=[0,NS]
        self.assertTrue(compare(a,b)["plausible_explanations"])
        del b[0]["metrics"]["throughput_ops_s"]
        self.assertFalse(compare(a,b)["plausible_explanations"])

    def test_histogram_merges_sample_counts_and_missing_values(self):
        m=Metrics()
        for value,count in ((10,95),(2000,5)):
            h=Histogram()
            for _ in range(count):
                h.add(value)
            m.add({"scheduler":{"runnable_wait":h.wire()}})
        metrics=m.finish({"ebpf":[1,NS+1]},None,10)
        self.assertEqual(metrics["scheduling_p95_ns"]["value"],10)
        self.assertEqual(metrics["scheduling_p99_ns"]["samples"],100)
        self.assertGreater(metrics["scheduling_p99_ns"]["value"],1000)
        self.assertNotIn("syscalls_s",metrics)
        self.assertEqual(metrics["runnable_wait_ns"]["value"],10950)

    def test_independent_request_quantiles_and_clock_guards(self):
        target=dict(tgid=42,process_start_ticks=10)
        clock=dict(boot_id="fixture",pid_namespace_inode=4)
        app=dict(target,**clock,clock="CLOCK_MONOTONIC",workload="request",start_ns=10,end_ns=1010,
                 request_latencies_ns=list(range(100)),completed=0,socket_retransmit_delta=0)
        m,linked=app_metrics(app,target,"request",[clock],{"ebpf":[0,2000]},10)
        self.assertTrue(linked)
        self.assertEqual([m[f"request_p{p}_ns"]["value"] for p in (50,95,99)],[49,94,98])
        self.assertEqual(m["execution_ns"]["value"],1000)
        self.assertEqual(m["throughput_ops_s"]["value"],0)
        self.assertEqual(m["tcp_retransmits_s"]["value"],0)
        for edit in ({"process_start_ticks":11},{"boot_id":"other"},{"clock":"wall"}):
            with self.assertRaises(ValueError):
                app_metrics(app|edit,target,"request",[clock],{"ebpf":[0,2000]},10)

    def test_manifest_to_ranked_regression_with_independent_outcome(self):
        clock = dict(boot_id="test-boot",pid_namespace_inode=9)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifests = []
            for i,(label,wait,ops) in enumerate((("fast",100_000,1000),("slow",15_000_000,400))):
                start = (i+1)*NS
                target = dict(tgid=30+i,process_start_ticks=30)
                meta = dict(type="aggregate_meta",schema="traceos.aggregate",version=1,
                            origin_monotonic_ns=start,window_ns=NS,aligned_captures=False,
                            inputs=[dict(clock,source="ebpf",starts_at_ns=start,ticks_per_second=100)])
                h = Histogram()
                for _ in range(40):
                    h.add(wait)
                scope = dict(target,tid=None,task_start_ticks=None,task_start_ns=None,
                             scheduler={"runnable_wait":h.wire()})
                window = dict(type="window",index=0,start_ns=0,end_ns_exclusive=NS,quality={},
                              entities=[scope,dict(scope,tid=target["tgid"],task_start_ns=start-5000)])
                family = dict(active=True,state="observed",coverage="no_reported_loss",
                              loss=dict(ring_drops=0,state_failures=0,unpaired_exits=0))
                footer = dict(type="aggregate_end",schema="traceos.aggregate",version=1,inputs=[
                    dict(source="ebpf",ended=True,status="ended_without_reported_gaps",end_ns=start+NS,
                         families={"scheduler":family},hooks=[])])
                capture = label+".ndjson"
                (root/capture).write_text("\n".join(json.dumps(x) for x in (meta,window,footer)))
                application = label+"-app.json"
                app = dict(clock,**target,clock="CLOCK_MONOTONIC",workload="fixture",completed=ops,
                           start_ns=start+10,end_ns=start+NS-10)
                (root/application).write_text(json.dumps(app))
                single = dict(id=label,pair="one",capture=capture,target=target,environment=ENV,application=application)
                manifest = dict(CONFIG,schema="traceos.benchmark",version=1,runs=[single],condition=label,
                                profile={"window_ms":1000,"filter_scope":"tgid"})
                path = root/(label+".json")
                path.write_text(json.dumps(manifest))
                manifests.append(path)
            result = compare_paths(*manifests)
            self.assertEqual(result["application_result"],"observed_regressed")
            self.assertEqual([e["candidate"] for e in result["plausible_explanations"]],["scheduling_delay"])
            self.assertEqual(result["inference"]["status"],"insufficient_non_tied_pairs")


if __name__=="__main__":
    unittest.main()

