import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"demo"))
from assess import assess

TARGET = dict(tgid=31,process_start_ticks=42)
APP = dict(start_ns=100,end_ns=180)
META = dict(coverage=[dict(families=dict(scheduler=dict(active=True,coverage="no_reported_loss",loss={"ring_drops":0})))])


def observation(name="scheduling_delay",tier=1,lo=100,hi=180):
    witness=dict(cause=name,supporting=["wait"],contradictory=[],quality_issues=[])
    case=dict(thread={"tid":31},ranked_causes=[witness],
              graph={"nodes":[dict(kind="measurement",id="wait",value=6,unit="ms"),
                              dict(kind="missing",id="site",text="Dispatch site unknown")]})
    return dict(process=TARGET,window=dict(start_monotonic_ns=lo,end_monotonic_ns_exclusive=hi,sources=["ebpf"]),
                ranked_causes=[dict(cause=name,rank_key=[tier,0,1],strongest_cases=[0])],cases=[case])


class Assessment(unittest.TestCase):
    def test_match_and_negative_control(self):
        data=[META,observation()]
        for bad,want in [(True,"true_positive"),(False,"false_positive")]:
            result=assess("schedule",bad,TARGET,APP,data)
            self.assertEqual(result["verdict"],want)
            self.assertEqual(result["witnesses"][0]["facts"][0]["value"],6)
            self.assertIn("Dispatch site unknown",result["missing_evidence"])

    def test_no_credit_for_related_or_tentative(self):
        for obs in (observation("cpu_contention"),observation(tier=0)):
            self.assertEqual(assess("schedule",True,TARGET,APP,[META,obs])["verdict"],"false_negative")
            self.assertEqual(assess("schedule",False,TARGET,APP,[META,obs])["verdict"],"true_negative")

    def test_clock_identity_and_preselection(self):
        short=observation(lo=100,hi=101)
        longer=observation("other")
        wrong=observation()|{"process":dict(TARGET,process_start_ticks=41)}
        result=assess("schedule",True,TARGET,APP,[META,short,longer,wrong])
        self.assertEqual(result["actual_ranking"],["other"])
        self.assertEqual(assess("schedule",True,TARGET,APP,[META,observation(lo=180,hi=190)])["verdict"],"inconclusive")

    def test_loss_and_missing_capability(self):
        meta=copy.deepcopy(META)
        meta["coverage"][0]["families"]["scheduler"].update(coverage="degraded",loss={"ring_drops":8})
        result=assess("schedule",True,TARGET,APP,[meta,observation()])
        self.assertEqual((result["observed_classification"],result["verdict"]),("true_positive","inconclusive"))
        self.assertEqual(result["loss"]["scheduler"]["ring_drops"],8)
        self.assertIn("block",assess("disk",True,TARGET,APP,[META,observation()])["missing_families"])


if __name__=="__main__":
    unittest.main()
