"""Score finalized blind diagnostic reports against the experimental treatment."""
from collections import Counter

# Fixed before collection. Each negative control tests its matched target hypothesis.
TRUTH = {
    "cpu": ("cpu_contention", ["scheduler","procfs"], "scheduling_delay"),
    "lock": ("synchronization_wait", ["syscalls"], None),
    "syscall": ("kernel_interaction", ["syscalls"], None),
    "disk": ("storage_wait", ["block","syscalls"], None),
    "schedule": ("scheduling_delay", ["scheduler"], "cpu_contention"),
    "network": ("network_wait", ["tcp","syscalls"], None),
}


def assess(scenario, bad, target, app, diagnostics):
    expected, required, related = TRUTH[scenario]
    meta = diagnostics[0]
    families = {k:v for source in meta["coverage"] for k,v in source["families"].items()}
    missing = [f for f in required if not families.get(f,{}).get("active")]
    loss = {f:info["loss"] for f,info in families.items() if info.get("active")}
    limitations = [f"{f} coverage {families[f].get('coverage')}" for f in required
                   if f in families and families[f].get("coverage") in ("unknown","degraded")]
    for source in meta["coverage"]:
        if required and set(required).intersection(source["families"]) and source.get("ended") is False:
            limitations.append("Required source ended incompletely")
    for family in required:
        info = families.get(family,{})
        if bad and info.get("state") in ("no_observations","unavailable"):
            limitations.append(f"No observed {family} data for the intervention")
    windows = []
    for row in diagnostics:
        if row.get("process") != target:
            continue
        w = row["window"]
        overlap = min(app["end_ns"],w["end_monotonic_ns_exclusive"])-max(app["start_ns"],w["start_monotonic_ns"])
        if overlap > 0 and "ebpf" in w["sources"]:
            windows.append((overlap,len(w["sources"]),-w["start_monotonic_ns"],row))
    chosen = max(windows,key=lambda x:x[:3])[-1] if windows else None
    ranked, witnesses, unavailable = [], [], set()
    observed = []
    if chosen:
        if "procfs" in required and "procfs" not in chosen["window"]["sources"]:
            limitations.append("No aligned procfs interval in selected window")
        for case in chosen["cases"]:
            observed.append(dict(thread=case["thread"],facts=[n for n in case["graph"]["nodes"] if n["kind"]=="measurement"]))
            unavailable.update(n["text"] for n in case["graph"]["nodes"] if n["kind"]=="missing")
        for c in chosen["ranked_causes"]:
            case = chosen["cases"][c["strongest_cases"][0]]
            witness = next(v for v in case["ranked_causes"] if v["cause"]==c["cause"])
            facts = [n for n in case["graph"]["nodes"] if n["id"] in witness["supporting"]+witness["contradictory"]]
            witnesses.append(dict(cause=c["cause"],thread=case["thread"],facts=facts,evidence=witness))
            if c["rank_key"][0]>0:
                ranked.append(c["cause"])
    positive = expected in ranked
    if bad:
        verdict = "true_positive" if positive else "false_negative"
    else:
        verdict = "false_positive" if positive else "true_negative"
    qualified = "inconclusive" if missing or limitations or not chosen else verdict
    return dict(expected=expected if bad else None, matched_hypothesis=expected, verdict=qualified,
                observed_classification=verdict if chosen else "no_observation",
                actual_ranking=[c["cause"] for c in chosen["ranked_causes"]] if chosen else [],
                supported_ranking=ranked, top1=bool(ranked and ranked[0]==expected) if bad else None,
                related_observed=related if related in ranked else None,
                other_observed=[k for k in ranked if k!=expected], window=chosen["window"] if chosen else None,
                witnesses=witnesses, missing_families=missing, missing_evidence=sorted(unavailable),
                observations=observed, coverage_limits=limitations, loss=loss, source_coverage=meta["coverage"])


def summarize(comparison, measured):
    metrics = {m["metric"]:m for m in comparison["metric_changes"]}
    counts = {}
    for condition in ("A","B"):
        totals = Counter()
        for run in measured:
            if run["condition"]==condition:
                totals.update(run["application"])
        counts[condition]=dict(totals)
    return dict(application_result=comparison["application_result"], inference=comparison["inference"],
                request_counts=counts,
                comparable=comparison["comparable_settings"], warnings=comparison["warnings"]+comparison["incompatibilities"],
                metrics={k:metrics[k] for k in ("throughput_ops_s","request_p50_ns","request_p95_ns","request_p99_ns")},
                verdict_counts=dict(Counter(r["verdict"] for r in measured)), runs=measured)
