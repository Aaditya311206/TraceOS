"""Repeated-run comparison for same-workload TraceOS benchmarks."""
from collections import Counter
import json
import math
from pathlib import Path
from statistics import median

from detect import load_object
from run_metrics import APP, UNITS, read_run

REQUIRED_ENV = ("kernel", "arch", "affinity", "online_cpus", "memory_bytes", "cpu_limit")
FAMILIES = {
    "scheduler_wait": ["scheduler"], "scheduling_delay": ["scheduler"],
    "cpu_contention": ["procfs", "scheduler"], "kernel_interaction": ["syscalls"],
    "slow_syscall": ["syscalls"], "syscall_frequency": ["syscalls"], "context_switches": ["procfs"],
    "futex_overhead": ["syscalls", "scheduler"], "synchronization_wait": ["syscalls", "scheduler"],
    "block_latency": ["block"], "io_related_wait": ["block", "syscalls"], "storage_wait": ["block", "syscalls"],
    "tcp_rtt": ["tcp"], "tcp_retransmissions": ["tcp", "application"], "network_wait": ["tcp", "syscalls"],
    "rss_budget": ["procfs"], "storage_budget": ["procfs"], "resource_saturation": ["procfs", "application"],
    "sustained_degradation": ["application"],
}
TAIL_GATE = {"scheduler": "scheduling_p95_ns", "block": "block_p95_ns", "tcp": "tcp_rtt_p95_ns"}
DETECTION_GATE = {"scheduling_delay":"scheduler_wait","synchronization_wait":"futex_overhead",
                  "kernel_interaction":"syscall_frequency","storage_wait":"block_latency",
                  "network_wait":"tcp_rtt"}
MECHANISMS = {
    "scheduling_delay": ("runnable_wait_per_s",), "cpu_contention": ("runnable_wait_per_s",),
    "kernel_interaction": ("syscalls_s", "syscall_p95_ns"), "synchronization_wait": ("futex_elapsed_per_s",),
    "storage_wait": ("block_p95_ns",), "network_wait": ("tcp_rtt_p95_ns", "tcp_retransmits_s"),
    "resource_saturation": ("peak_rss_bytes", "accounted_storage_bytes_s"),
}


def summarize(values):
    if not values:
        return {"n": 0, "median": None}
    middle = median(values)
    mad = median(abs(v - middle) for v in values)
    return dict(n=len(values), median=middle, min=min(values), max=max(values), mad=mad,
                relative_mad=mad / abs(middle) if middle else None)


def sign_inference(diffs):
    nonzero = [x for x in diffs if x]
    n = len(nonzero)
    if n < 6:
        return {"status": "insufficient_non_tied_pairs", "pairs": len(diffs), "non_ties": n}
    k = min(sum(x > 0 for x in nonzero), sum(x < 0 for x in nonzero))
    probability = min(1, 2 * sum(math.comb(n, j) for j in range(k + 1)) / 2**n)
    ordered = sorted(diffs)
    size = len(ordered)
    # Largest equal-tail order-statistic index retaining at least 95% coverage.
    tail = 0
    cut = 0
    for j in range(size // 2):
        tail += math.comb(size, j)
        if 40 * tail > 2**size:
            break
        cut = j
    return dict(status="tested", method="two-sided exact paired sign test", p_value=probability,
                pairs=size, non_ties=n, paired_median_change=median(diffs),
                median_change_interval_95=[ordered[cut], ordered[-1-cut]])


def cohort_file(path):
    path = Path(path)
    spec = load_object(path)
    if spec.get("schema") != "traceos.benchmark" or spec.get("version") != 1:
        raise ValueError("expected traceos.benchmark version 1")
    for key in ("workload", "condition", "role"):
        if not isinstance(spec.get(key), str) or not spec[key].strip():
            raise ValueError(f"missing benchmark {key}")
    if not isinstance(spec.get("parameters"), dict) or not isinstance(spec.get("profile"), dict):
        raise ValueError("expected workload parameters and profiler configuration")
    if spec.get("primary") not in APP:
        raise ValueError("primary must identify an application metric")
    if type(spec.get("independent_pairs")) is not bool:
        raise ValueError("declare whether blocks are independent paired runs")
    runs = spec["runs"]
    if not isinstance(runs, list) or not 1 <= len(runs) <= 256:
        raise ValueError("expected 1..256 benchmark runs per cohort")
    for run in runs:
        if not isinstance(run.get("id"), str) or not run["id"] or type(run.get("warmup", False)) is not bool:
            raise ValueError("invalid run identity or warm-up flag")
        if not isinstance(run.get("environment"), dict):
            raise ValueError("each run needs an environment record")
        if spec["independent_pairs"] and not run.get("warmup") and not isinstance(run.get("pair"), str):
            raise ValueError("independent blocks require an explicit pair ID")
    return spec, [read_run(path.parent, r, spec) for r in runs]


def fingerprint(run):
    return sorted((src["source"], tuple(sorted(k for k,v in src["families"].items() if v["active"])),
                   tuple(sorted(h["hook"] for h in src.get("hooks", []) if h["attached"]))) for src in run["coverage"])


def comparison_checks(left, right, a, b):
    reject, warn = [], []
    for key in ("workload", "parameters", "profile", "role", "primary", "independent_pairs"):
        if left.get(key) != right.get(key):
            reject.append(f"Different {key}")
    env = [r["environment"] for r in a+b]
    for key in sorted(set(REQUIRED_ENV).union(*(e.keys() for e in env))):
        values = {json.dumps(e.get(key), sort_keys=True) for e in env}
        if len(values) > 1:
            reject.append(f"Different environment field {key}")
        elif values == {"null"}:
            warn.append(f"Unknown environment field {key}")
    if any(isinstance(e.get("cpu_limit"),dict) and e["cpu_limit"].get("cores") is None
           and e["cpu_limit"].get("basis") != "full cgroup v2 ancestor chain" for e in env):
        warn.append("Unknown environment CPU quota")
    if any(fingerprint(r) != fingerprint(a[0]) for r in a+b):
        reject.append("Different attached probes or telemetry sources")
    for src,k in (("ebpf","filter_scope"),("procfs","interval_ms")):
        eligible = [r for r in a+b if any(s["source"]==src for s in r["inputs"])]
        values = {r["recording_settings"].get(k) for r in eligible}
        if len(values-{None})>1:
            reject.append(f"Different recording setting {k}")
        if None in values:
            warn.append(f"Unknown recording setting {k}")
    for src in ("procfs", "ebpf"):
        spans = [r["spans_ns"].get(src) for r in a+b]
        if any(any(s["source"] == src for s in r["inputs"]) for r in a+b) and not all(spans):
            warn.append(f"Unknown {src} observation duration")
        if all(spans):
            times = [hi-lo for lo, hi in spans]
            if max(times) > min(times)*1.05:
                warn.append(f"Different {src} observation durations (>5%)")
    return reject, warn


def metric_change(name, a, b, incompatible):
    groups = [[r["metrics"].get(name, {}) for r in runs] for runs in (a,b)]
    summaries = [summarize([m["value"] for m in group if m.get("value") is not None]) for group in groups]
    old, new = (s["median"] for s in summaries)
    missing = any(s["n"] != len(g) for s,g in zip(summaries, groups))
    limited = any(m.get("quality") == "limited" for g in groups for m in g)
    flags = []
    if missing:
        flags.append("missing or undersampled runs")
    if limited:
        flags.append("limited telemetry quality")
    if any((s.get("relative_mad") or 0) > 0.20 for s in summaries):
        flags.append("high run-to-run variability")
    for summary,g in zip(summaries,groups):
        bounded = [m for m in g if m.get("value") is not None and "lower_ns" in m]
        if bounded:
            summary["median_histogram_bounds_ns"] = [median(m[key] for m in bounded) for key in ("lower_ns","upper_ns")]
    ranges = [s.get("median_histogram_bounds_ns") for s in summaries]
    if all(ranges) and max(r[0] for r in ranges) <= min(r[1] for r in ranges):
        flags.append("median histogram bounds overlap")
    usable = not incompatible and None not in (old, new)
    delta = new-old if usable else None
    percent = 100*delta/old if usable and old else None
    direction = "unavailable"
    if usable:
        if delta == 0:
            direction = "unchanged"
        elif name in APP:
            better = delta > 0 if name == "throughput_ops_s" else delta < 0
            direction = "improved" if better else "regressed"
        else:
            direction = "higher" if delta > 0 else "lower"
    latency_direction = None
    if usable and name not in APP and name.endswith(("_p50_ns","_p95_ns","_p99_ns","_mean_ns")):
        latency_direction = "improved" if delta < 0 else "regressed" if delta > 0 else "unchanged"
        if flags and delta:
            latency_direction = "uncertain"
    return dict(metric=name, unit=UNITS[name], baseline=summaries[0], current=summaries[1],
                latency_direction=latency_direction,
                difference=delta, percent_change=percent, direction=direction, flags=flags)


def transitions(kind, a, b, comparable, equivalent_windows):
    result = []
    for key in sorted({k for run in a+b for k in run[kind]}):
        sides = [[run[kind][key] for run in side if key in run[kind]] for side in (a,b)]
        counts = [len(side) for side in sides]
        sources = FAMILIES.get(key, [])
        def visible(run, family):
            if family == "application":
                return run["application_inside_capture"]
            if not run["families"].get(family):
                return False
            if family in TAIL_GATE:
                return run["metrics"].get(TAIL_GATE[family], {}).get("value") is not None
            return True
        def qualified_run(run):
            coverage = run.get("detector_coverage", {})
            gate = DETECTION_GATE.get(key,key)
            return (not run["window_issues"] and not run.get("gap_windows") and not coverage.get("short_windows")
                    and not coverage.get("insufficient:"+gate) and all(visible(run, f) for f in sources))
        adequate = comparable and equivalent_windows and sources and all(qualified_run(run) for run in a+b)
        if kind == "findings":
            levels = [summarize([x["severity"]["ratio"] for x in side])["median"] for side in sides]
            limited = any(x["evidence_quality"]["grade"] == "limited" for side in sides for x in side)
        else:
            levels = [summarize([x["rank"] for x in side])["median"] for side in sides]
            limited = any(x["witness"]["tier"] == "tentative" for side in sides for x in side)
        qualified = adequate and not limited
        if not comparable:
            status = "incompatible"
        elif counts[0] == 0:
            status = "newly_observed" if qualified and counts[1] == len(b) else "observed_only_in_current"
        elif counts[1] == 0:
            status = "resolved_in_observed_runs" if qualified and counts[0] == len(a) else "observed_only_in_baseline"
        elif not qualified or counts != [len(a),len(b)]:
            status = "mixed_or_limited"
        elif kind == "findings":
            status = "worsened" if levels[1] > levels[0] else "less_severe" if levels[1] < levels[0] else "stable"
        else:
            status = "rank_changed" if levels[0] != levels[1] else "stable_rank"
        result.append(dict(name=key, change=status, observed_runs=counts, total_runs=[len(a),len(b)],
                           median_severity_ratio=levels if kind=="findings" else None,
                           median_rank=levels if kind=="causes" else None))
    return result


def compare_series(left, right, all_a, all_b):
    for field in ("id", "sha256"):
        values = [r[field] for r in all_a+all_b]
        if len(set(values)) != len(values):
            raise ValueError(f"duplicate run {field}; repeated captures cannot serve as replicates")
    lifetimes = set()
    for run in all_a+all_b:
        src = next((s for s in run["inputs"] if s.get("boot_id") and s.get("pid_namespace_inode")), {})
        if src and left["independent_pairs"]:
            key = (src["boot_id"], src["pid_namespace_inode"], run["target"]["tgid"], run["target"]["process_start_ticks"])
            if key in lifetimes:
                raise ValueError("paired runs reuse the same process generation")
            lifetimes.add(key)
    a,b = ([r for r in group if not r["warmup"]] for group in (all_a,all_b))
    if not a or not b:
        raise ValueError("both cohorts need a measured run")
    reject, warnings = comparison_checks(left, right, a, b)
    equivalent_windows = not any("duration" in w for w in warnings)
    changes = {k:metric_change(k,a,b,reject or (k=="runnable_wait_ns" and not equivalent_windows)) for k in UNITS}
    primary = left["primary"]
    outcome = changes[primary]
    inference = {"status": "descriptive_only"}
    verdict = "incompatible" if reject else "insufficient_application_evidence"
    indexed = [{r["pair"]:r for r in g} for g in (a,b)]
    if left["independent_pairs"] and (any(len(idx)!=len(g) for idx,g in zip(indexed,(a,b))) or
                                      indexed[0].keys()!=indexed[1].keys()):
        raise ValueError("paired comparison requires unique matched block IDs")
    if not reject and outcome["difference"] is not None and "missing or undersampled runs" not in outcome["flags"]:
        verdict = "observed_" + outcome["direction"]
        if left["independent_pairs"] and not any(w.startswith("Unknown") for w in warnings):
            diffs = [indexed[1][k]["metrics"][primary]["value"] - r["metrics"][primary]["value"]
                     for k,r in indexed[0].items()]
            inference = sign_inference(diffs)
            if (inference.get("p_value", 1) <= 0.05 and outcome["difference"]*median(diffs)>0
                    and outcome["direction"] in ("regressed","improved")):
                verdict = "supported_" + ("regression" if outcome["direction"]=="regressed" else "improvement")
    findings = transitions("findings",a,b,not reject,equivalent_windows)
    rankings = transitions("causes",a,b,not reject,equivalent_windows)
    explanations = []
    if verdict in ("observed_regressed","supported_regression"):
        for change in rankings:
            name = change["name"]
            witnesses = []
            for r in b:
                c = r["causes"].get(name)
                if not c or c["witness"]["tier"] == "tentative" or not r["application_inside_capture"]:
                    continue
                lo, hi = r["application_interval_ns"]
                win = c["window"]
                if max(lo,win["start_monotonic_ns"]) >= min(hi,win["end_monotonic_ns_exclusive"]):
                    continue
                before = indexed[0][r["pair"]]["metrics"][primary]["value"] if left["independent_pairs"] else outcome["baseline"]["median"]
                after = r["metrics"][primary]["value"]
                reference = [indexed[0][r["pair"]]] if left["independent_pairs"] else a
                if not all(rr["application_inside_capture"] for rr in reference):
                    continue
                concurrent_changes = []
                for metric in MECHANISMS.get(name, ()):
                    prior = [rr["metrics"].get(metric,{}) for rr in reference]
                    now = r["metrics"].get(metric,{})
                    if any(m.get("value") is None or m.get("quality") != "measured" for m in prior+[now]):
                        continue
                    old = median(m["value"] for m in prior)
                    if now.get("lower_ns",now["value"]) > median(m.get("upper_ns",m["value"]) for m in prior):
                        concurrent_changes.append(dict(metric=metric, unit=UNITS[metric], baseline=old,
                                                       current=now["value"], difference=now["value"]-old))
                if concurrent_changes and (after-before) * (-1 if primary=="throughput_ops_s" else 1) > 0:
                    witnesses.append(dict(run=r["id"], rank=c["rank"], facts=c["facts"], thread=c["thread"],
                                          measurement_changes=concurrent_changes, primary_before=before, primary_after=after,
                                          window=win, contrary=c["witness"]["contradictory"], missing=c["witness"]["missing"],
                                          alternative=c["witness"]["alternative"], investigate=c["witness"]["investigate"]))
            if witnesses:
                explanations.append(dict(candidate=name, change=change["change"], witnesses=witnesses))
    explanations.sort(key=lambda e:(-len(e["witnesses"]),median(w["rank"] for w in e["witnesses"]),e["candidate"]))
    return dict(schema="traceos.regression", version=1, comparable_settings=not reject, incompatibilities=reject,
                warnings=warnings, primary=primary, application_result=verdict, inference=inference,
                metric_changes=list(changes.values()), finding_changes=findings, ranked_explanation_changes=rankings,
                plausible_explanations=explanations, baseline={k:v for k,v in left.items() if k!="runs"},
                current={k:v for k,v in right.items() if k!="runs"}, runs={"baseline":all_a,"current":all_b},
                limitations=["Run medians give equal weight to executions. Capture duration and completed wait time do not measure application throughput.",
                             "Evidence describes co-occurrence within a target generation and window. Competing explanations remain possible.",
                             "Only the prespecified application endpoint is tested. Independent comparable blocks are a study-design assumption."])


def render(report):
    print("Application result:",report["application_result"],"for",report["primary"])
    print("Primary inference:",report["inference"])
    for row in report["metric_changes"]:
        a,b = row["baseline"],row["current"]
        if a["n"] or b["n"]:
            print(f"{row['metric']} ({row['unit']}): {a['median']} -> {b['median']}; change {row['difference']}, "
                  f"percent {row['percent_change']}; {row['direction']}; n={a['n']}/{b['n']}, "
                  f"MAD={a.get('mad')}/{b.get('mad')} {' '.join(row['flags'])}")
    for change in report["finding_changes"] + report["ranked_explanation_changes"]:
        levels = change["median_rank"] if change["median_rank"] is not None else change["median_severity_ratio"]
        print(change["name"],change["change"],change["observed_runs"],"of",change["total_runs"],"median rank or severity:",levels)
    for label, runs in report["runs"].items():
        for run in runs:
            for src in run["coverage"]:
                for family, info in src["families"].items():
                    if info["coverage"] in ("degraded","unknown"):
                        print("Coverage:",label,run["id"],family,info["coverage"],info["loss"])
    absent = [m["metric"] for m in report["metric_changes"] if m["direction"]=="unavailable"]
    if absent:
        print("Unavailable comparisons:",", ".join(absent))
    for e in report["plausible_explanations"]:
        w = e["witnesses"][0]
        print("Possible explanation:",e["candidate"],"in",len(e["witnesses"]),"current runs")
        print("Example:",w["run"],[(f["id"],f["value"],f["unit"]) for f in w["facts"]])
        print("Measured changes:",w["measurement_changes"])
        print("Contrary:",w["contrary"],"Missing:",w["missing"],"Alternative:",w["alternative"])
        print("Investigate:",w["investigate"])
    for note in report["warnings"] + report["incompatibilities"] + report["limitations"]:
        print("-",note)


def compare_paths(baseline,current):
    left,a = cohort_file(baseline)
    right,b = cohort_file(current)
    return compare_series(left,right,a,b)

