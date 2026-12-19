import copy
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"analysis"),str(ROOT/"demo")]
from phase import analyze_thread, interpret, phase_quality, NS
from refine import scores

def event(ns,length,kind,detail=0,category=None):
    return ns,length,kind,detail,category,0,None,None


def reference():
    thread=analyze_thread([],NS,30)
    return dict(schema="traceos.phase",version=1,boot_id="a",protocol={"workers":2},target={"tgid":1},
                numbers={},application=dict(completed=100,operations_s=100,failed=0,mean_ns=1000,p95_ns=1000),
                duration_ns=NS,threads=[dict(thread,tid=1,start_ns=123)],
                client_observations=dict(peer_ack_delay_ns=None,peer_ack_count=None),
                quality={k:{"issues":[]} for k in ("scheduler","syscalls","block","tcp")})


class Reliability(unittest.TestCase):
    def test_observed_sleep_requires_same_next_dispatch(self):
        events=[event(10,5,"on_cpu"),event(25,0,"wake"),event(30,5,"runnable",1),
                event(40,10,"on_cpu"),event(41,34,"syscall",202,"futex")]
        self.assertEqual(analyze_thread(events,50,1)["futex_blocked_overlap_ns"],15)
        events[3]=event(40,8,"on_cpu")
        self.assertEqual(analyze_thread(events,50,1)["futex_blocked_overlap_ns"],0)

    def test_nested_guest_requests_count_time_once(self):
        e=[event(8,6,"block_complete"),event(9,4,"block_complete"),event(12,11,"syscall",17,"file_api"),
           event(20,4,"block_complete")]
        t=analyze_thread(e,25,1)
        self.assertEqual((t["file_calls_with_service"],t["nested_block_requests"],t["nested_service_ns"]),(1,2,7))
        self.assertEqual(t["nested_service_blocked_ns"],0)

    def test_timed_unpaired_exits_fail_closed(self):
        info=dict(active=True,accepted=100,loss=dict(unpaired_exits=4,ring_drops=0,state_failures=0,received=100,emitted=100))
        src=dict(ended=True,diagnostics={})
        for last,good in ((None,False),(0,False),(99,True),(100,False),(120,False)):
            self.assertEqual(not phase_quality(info,src,100,1,last,100)["issues"],good)
        for k in ("ring_drops","state_failures","emitted","received"):
            damaged=copy.deepcopy(info)
            damaged["loss"][k]+=1
            self.assertTrue(phase_quality(damaged,src,100,1,99,100)["issues"])

    def test_high_wait_burden_needs_impact_and_reference(self):
        base=reference()
        r=copy.deepcopy(base)
        r["target"]={"tgid":2}
        r["threads"][0].update(runnable_ns=int(.9*NS),runnable_count=100,on_cpu_ns=int(.05*NS))
        self.assertFalse(interpret(r,base)["candidates"])
        r["application"].update(operations_s=4,completed=4,p95_ns=None)
        self.assertIn("scheduling_delay",interpret(r,base)["candidates"])
        base["threads"][0]["runnable_ns"]=int(.95*NS)
        self.assertFalse(interpret(r,base)["candidates"])
        with self.assertRaises(ValueError):
            interpret(r,r)
        with self.assertRaises(ValueError):
            interpret(r,dict(base,protocol={"workers":8}))

    def test_measured_vs_limited_and_peer_pause(self):
        base=reference()
        r=copy.deepcopy(base)
        r["target"]={"tgid":3}
        r["application"].update(mean_ns=2000,p95_ns=3000)
        r["threads"][0].update(futex_p95_ns=20_000_000,futex_ns=NS//2,futex_blocked_overlap_ns=NS//3,
                               tcp_srtt_samples=99)
        r["quality"]["syscalls"]["issues"]=["unknown unpaired timing"]
        r["client_observations"]=dict(peer_ack_count=80,peer_ack_delay_ns=150000)
        base["client_observations"]=dict(peer_ack_count=0,peer_ack_delay_ns=0)
        d=interpret(r,base)
        self.assertEqual({x["cause"]:x["quality"] for x in d["ranked_causes"]},
                         {"synchronization_wait":"limited","peer_response_wait":"measured_association"})
        self.assertNotIn("network_wait",d["candidates"])

    def test_syscall_volume_needs_application_cost(self):
        base=reference()
        r=copy.deepcopy(base)
        r.update(target={"tgid":2},numbers={"39":[30000,200_000_000]})
        self.assertNotIn("kernel_interaction",interpret(r,base)["candidates"])
        r["application"].update(mean_ns=8000,p95_ns=9000)
        self.assertIn("kernel_interaction",interpret(r,base)["candidates"])
        r["numbers"]["39"][1]=1000
        self.assertNotIn("kernel_interaction",interpret(r,base)["candidates"])

    def test_service_witness_requires_overlapping_blocked_time(self):
        base=reference()
        r=copy.deepcopy(base)
        r["target"]={"tgid":2}
        r["application"].update(mean_ns=8000,p95_ns=9000)
        t=r["threads"][0]
        t.update(file_calls_with_service=50,nested_service_ns=240_000_000,nested_service_blocked_ns=0,
                 calls_by_category={"file_api":[50,300_000_000]})
        self.assertNotIn("storage_wait",interpret(r,base)["candidates"])
        t["nested_service_blocked_ns"]=200_000_000
        self.assertIn("storage_wait",interpret(r,base)["candidates"])

    def test_coverage_denominators(self):
        result=scores(["false_negative","inconclusive","true_positive","inconclusive"])
        self.assertEqual((result["coverage"],result["correctness_among_qualified"]),(.5,.5))
        self.assertEqual((result["precision"],result["recall_among_qualified"]), (1, .5))
        abstain = scores(["inconclusive"])
        self.assertIsNone(abstain["correctness_among_qualified"])
        self.assertIsNone(abstain["precision"])
        self.assertIsNone(abstain["recall_among_qualified"])
        self.assertEqual(scores(["false_negative"])["recall_among_qualified"], 0)


if __name__=="__main__":
    unittest.main()
