"""Read-only cross-check of a complete M10 host archive. No benchmark imports."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
from statistics import median


def load(path):
    return json.loads(path.read_bytes())


def check(ok, context):
    if not ok:
        raise ValueError(f"Evidence mismatch: {context}")


def equal(a, b):
    if a is None or b is None:
        check(a is b, (a, b))
    else:
        check(math.isclose(a, b, abs_tol=1e-8), (a, b))


def percentile(values, p):
    return sorted(values)[math.ceil(len(values) * p / 100) - 1]


def kernel(path, app=None):
    counts, losses, durations = Counter(), {}, defaultdict(list)
    selected = set()
    inside = 0
    with path.open() as stream:
        header = json.loads(next(stream))
        for line in stream:
            row = json.loads(line)
            kind = row["type"]
            if kind == "kernel_target":
                selected.add(row["tgid"])
                if app and "process_start_ticks" in app:
                    check(app["process_start_ticks"] == row["process_start_ticks"], path)
            elif kind == "kernel_event":
                check(row["tgid"] in selected, path)
                counts[row["family"]] += 1
                if row["event"] in ("original_bio_complete", "block_complete"):
                    durations[row["event"]].append(row["duration_ns"])
                if app and app["start_ns"] <= row["ts_ns"] < app["end_ns"]:
                    inside += 1
            elif kind == "kernel_loss":
                losses[row["family"]] = row
    check(row["type"] == "kernel_end" and not row["error"] and losses, path)
    if app:
        check(header["started_ns"] <= app["start_ns"] < app["end_ns"] <= row["ts_ns"], path)
        check(selected == {app["pid"]}, path)
        for key in ("clock", "boot_id", "pid_namespace_inode"):
            if key in app:
                check(header[key] == app[key], path)
    seconds = (row["ts_ns"] - header["started_ns"]) / 1e9
    check(counts.keys() <= losses.keys() and seconds > 0, path)
    families = {}
    for name, loss in losses.items():
        n = counts[name]
        check(n == loss["emitted"] == loss["received"], path)
        attempts = n + loss["ring_drops"]
        families[name] = dict(n=n, events_s=n/seconds, drops=loss["ring_drops"],
                              drop_pct=100*loss["ring_drops"]/attempts if attempts else None,
                              state=loss["state_failures"], unpaired=loss["unpaired_exits"],
                              last_unpaired_ns=loss.get("last_unpaired_exit_ns"))
    return dict(families=families, seconds=seconds, in_phase=inside if app else None,
                block={k:dict(n=len(v), p95_ns=percentile(v, 95)) for k,v in durations.items()})


def resources(path, app):
    start, end = load(path)
    check(start["ns"] <= app["start_ns"] < app["end_ns"] <= end["ns"], path)
    a, b = start["processes"], end["processes"]
    check(a.keys() == b.keys(), f"process churn in {path}")
    for pid in b:
        check(a[pid]["start"] == b[pid]["start"], path)
    for role in sorted({v["role"] for v in b.values()}):
        ids = [pid for pid in b if b[pid]["role"] == role]
        delta = sum(b[i]["cpu"] - a[i]["cpu"] for i in ids)
        pss = [b[i]["pss"] for i in ids]
        yield role, dict(cpu_pct=100*delta/((end["ns"] - start["ns"])/1e9),
                         rss=sum(b[i]["rss"] for i in ids), pss=None if None in pss else sum(pss))


def overhead(root, workload):
    saved = load(root/"summary.json")[workload]
    values, costs, power, scheduler = {}, defaultdict(list), Counter(), []
    for i in range(9):
        for mode in "ABCDE":
            folder = root/f"{workload}-{i}-{mode}"
            trial = load(folder/"trial.json")
            power[trial["power"].get("/sys/class/power_supply/ADP1/online", "unknown")] += 1
            check(trial["valid"] and trial["warmup"] == (i == 0), folder)
            app = load(folder/("client.json" if workload == "server" else "application.json"))
            elapsed = (app["end_ns"] - app["start_ns"])/1e9
            metrics = dict(throughput=app["completed"]/elapsed)
            if workload == "server":
                latency = app["request_latencies_ns"]
                server = json.loads((folder/"server.ndjson").read_text().splitlines()[-1])
                check(server["completed"] == len(latency) == app["completed"] == app["offered"] == 360
                      and not any(app[k] for k in ("failed","missed_slots","wrong_replies")), folder)
                for p in (50, 95, 99):
                    metrics[f"p{p}_ns"] = percentile(latency, p)
            for k,v in metrics.items():
                equal(v, trial[k])
            if mode == "C":
                result = kernel(folder/"profile.ndjson", dict(app, pid=trial["pid"]))
                family = result["families"]["scheduler"]
                check(not (family["drops"] or family["state"]) and result["in_phase"], folder)
                if i:
                    scheduler.append(result)
            if not i:
                continue
            values[i, mode] = metrics
            for role, row in resources(folder/"trees.json", app):
                for field, v in row.items():
                    costs[mode,role,field].append(v)
    footprint = {}
    for (mode,role,field), samples in costs.items():
        available = [x for x in samples if x is not None]
        value = median(available) if available else None
        target = saved["modes"][mode]["resources"][role][field]
        check(len(available) == target["n"], (mode, role, field))
        equal(value, target["median"])
        footprint.setdefault(mode+"/"+role, {})[field] = value
    effects = {}
    for measured, base in ("BA","CA","DA","EA","ED"):
        key = measured+"-"+base
        effects[key] = {}
        for metric in values[1, "A"]:
            sign = -1 if metric == "throughput" else 1
            paired = [sign*100*(values[i,measured][metric]/values[i,base][metric]-1) for i in range(1,9)]
            mid = median(paired)
            mad = median(abs(x-mid) for x in paired)
            ref = saved["comparisons"][key][metric]
            check(ref["n"] == len(paired), key)
            for i,v in enumerate(paired,1):
                equal(v,ref["pairs"][str(i)])
            for v,expected in zip([mid,mad,min(paired),max(paired)],
                                  [ref["median"],ref["mad"],*ref["interval"]], strict=True):
                equal(v,expected)
            effects[key][metric] = [mid,mad,min(paired),max(paired)]
    return dict(effects=effects, footprint=footprint, ac_online=dict(power),
                scheduler_events=sum(x["families"]["scheduler"]["n"] for x in scheduler),
                in_phase=sum(x["in_phase"] for x in scheduler))


def pressure(root):
    data = {}
    for key, ref in load(root/"stress.json").items():
        path = root/"pressure"/(key+"/events.ndjson" if "mode" in ref else key+".ndjson")
        obs = kernel(path)
        check(ref["released"], key)
        equal(obs["seconds"],ref["seconds"])
        for family, measured in obs["families"].items():
            stored = ref["families"][family]
            for field, origin in (("events_s","events_s"),("drops","ring_drops"),
                                  ("unpaired","unpaired_exits"),("state","state_failures")):
                equal(measured[field],stored[origin])
        data[key] = obs
    return data


def dashboard(root, reference):
    folder = root/"dashboard"
    saved = load(root/"dashboard.json")
    trace = load(folder/"resume.json")
    path = folder/"state"/trace["urls"][0].split("/")[3]/"procfs.ndjson"
    pos, samples = 0, []
    with path.open("rb") as stream:
        for cursor in trace["cursors"]:
            line = next(stream)
            pos += len(line)
            check(cursor == pos, "unexpected SSE cursor")
            item = json.loads(line)
            if item.get("scope") == "process" and item["type"] == "sample":
                samples.append(item["ts_ns"])
        tail = sum(1 for _ in stream)
    check(samples == [s[1] for s in trace["samples"]], "SSE samples")
    check(len(trace["opens"]) == 2 and not trace["errors"], "web client")
    stats = dict(first_sample_ms=trace["samples"][0][0], first_render_ms=trace["draws"][0][0],
                 resume_ms=trace["samples"][trace["before"]][0]-trace["cut"],
                 records=len(trace["cursors"]), process_samples=len(samples), seconds=trace["end"]/1000)
    for k,v in stats.items():
        equal(v,saved["sse"][k])
    pss = [sum(p["pss"] for p in row["processes"].values() if p["role"]=="browser")
           for row in load(folder/"memory.json")]
    # The first host benchmark discarded the last snapshot unconditionally.
    reported = saved["sse"]["peak_browser_pss"]
    old = load(root/"manifest.json")["revision"].startswith("36a1aa6")
    equal(max(pss[:-1] if old else pss), reported)
    raw = (reference/"standard/study-4/r003/telemetry/events.ndjson").read_bytes()
    imported, = (folder/"state").glob("*/kernel.ndjson")
    timeline = load(folder/"timeline.json")
    count = sum(json.loads(line)["type"]=="kernel_event" for line in raw.splitlines())
    check(raw == imported.read_bytes() and hashlib.sha256(raw).hexdigest() == timeline["sha256"]
          and len(raw) == timeline["bytes"] and timeline == saved["timeline"]
          and f"5,000 plotted events of {count:,} matching" in timeline["preview"], "timeline")
    return dict(stats, tail_records=tail, reported_peak_pss=reported, pss_bytes=[pss[0], max(pss), pss[-1]],
                timeline_ms=timeline["ms"], events=count)


def analysis(root):
    results = {}
    for size in ("small","medium","large"):
        folder = root/size
        timing = load(folder/"timing.json")
        raw = kernel(Path(timing["aggregate"]["inputs"][1]))
        n = sum(v["n"] for v in raw["families"].values())
        check(load(folder/"accepted.json") == {k:v["n"] for k,v in raw["families"].items()}, size)
        for step,t in timing.items():
            label = "comparison" if step == "compare" else step
            seconds, rss = (folder/(label+".time")).read_text().split()
            equal(t["seconds"],float(seconds))
            equal(t["max_rss_kib"],int(rss))
            equal(t["bytes"],sum(Path(f).stat().st_size for f in t["inputs"]))
            if step != "compare":
                equal(n,t["events"])
            else:
                underlying = 0
                for path in map(Path, t["inputs"]):
                    if path.name == "aggregate.ndjson":
                        with path.open() as stream:
                            footer = json.loads(list(stream)[-1])
                        underlying += sum(f["accepted"] for src in footer["inputs"]
                                          if src["source"] == "ebpf" for f in src["families"].values())
                equal(underlying, t["events"])
        results[size] = dict(events=n, kernel_records_per_second=n/timing["aggregate"]["seconds"],
                             stages={k:[v["seconds"],v["max_rss_kib"]] for k,v in timing.items()})
    return results


def score(counts):
    keys = ("true_positive","true_negative","false_positive","false_negative","inconclusive")
    tp,tn,fp,fn,unknown = (counts[k] for k in keys)
    n = tp+tn+fp+fn
    total = n+unknown
    return dict(counts={k:counts[k] for k in keys}, total=total, qualified=n, coverage=n/total,
                precision=tp/(tp+fp) if tp+fp else None, recall_among_qualified=tp/(tp+fn) if tp+fn else None,
                correctness_among_qualified=(tp+tn)/n if n else None)


def diagnoses(root, levels, saved):
    total, windows, peer = Counter(), Counter(), Counter()
    groups, reasons = {}, Counter()
    ordered = 0
    for level in levels:
        reports = root/(level+"-analysis")
        studies = load(reports/"reliability.json")["studies"]
        check(len(studies) == 6, level)
        for i, study in enumerate(studies, 1):
            name = f"study-{i}"
            folder = root/level/name
            plan = load(folder/"ground-truth.json")
            rows = {r["id"]:r for r in study["runs"]}
            phase = Counter()
            for slot in plan["schedule"]:
                trial = folder/slot["run"]
                with (trial/"analysis/aggregate.ndjson").open() as f:
                    check(json.loads(next(f))["kernel_event_order"] == "offline_event_time", trial)
                ordered += 1
                if slot["warmup"]:
                    continue
                row = rows.pop(slot["run"])
                check(row["condition"] == slot["condition"], trial)
                app = load(trial/"application/measured.json")
                check(app["offered"] == app["missed_slots"]+app["completed"]+app["failed"]
                      and app["completed"] == len(app["request_latencies_ns"]) and not app["wrong_replies"], trial)
                original = load(trial/"assessment.json")
                info = load(reports/name/(slot["run"]+".json"))
                check(info["phase_ns"] == [app["start_ns"],app["end_ns"]], trial)
                found = set(original["supported_ranking"])
                for cause, evidence in info["interpretation"]["candidates"].items():
                    if any(not w["issues"] for w in evidence):
                        found.add(cause)
                check(found == set(row["after"]["supported_causes"]), trial)
                positive = slot["condition"] == plan["inefficient"]
                match = plan["expected"] in found
                verdict = ("true_" if match == positive else "false_") + ("positive" if match else "negative")
                limits = row["after"]["limitations"]
                if limits:
                    verdict = "inconclusive"
                    reasons.update(limits)
                check(verdict == row["after"]["verdict"], trial)
                phase[verdict] += 1
                windows[original["verdict"]] += 1
                if "peer_pacing_verdict" in row:
                    peer[row["peer_pacing_verdict"]] += 1
            check(not rows, name)
            groups[level+"/"+plan["scenario"]] = score(phase)
            total.update(phase)
    check(score(total) == saved["phase"] and score(windows) == saved["windows"]
          and score(peer) == saved["peer_pacing"] and groups == saved["by_design"]
          and ordered == saved["ordered_aggregates"], root)
    return dict(phase=score(total), reasons=reasons, ordered=ordered)


def study_captures(root):
    """Count the underlying host records, including all warm-ups, separately from scoring."""
    totals = Counter()
    for level in ("lower", "higher"):
        for trial in sorted((root/level).glob("study-*/r[0-9][0-9][0-9]")):
            app = load(trial/"application/measured.json")
            obs = kernel(trial/"telemetry/events.ndjson", dict(app, pid=app["tgid"]))
            with (trial/"analysis/aggregate.ndjson").open() as stream:
                header = json.loads(next(stream))
                footer = json.loads(list(stream)[-1])
            check(header["aligned_captures"] and header["kernel_event_order"] == "offline_event_time", trial)
            check(all(s["ended"] and s["end_ns"] >= app["end_ns"] for s in footer["inputs"]), trial)
            families, = [s["families"] for s in footer["inputs"] if s["source"] == "ebpf"]
            check(set(families) == set(obs["families"]) == {"scheduler","syscalls","block","tcp"}, trial)
            for name, row in obs["families"].items():
                check(families[name]["active"] and families[name]["accepted"] == row["n"], trial)
                totals[name] += row["n"]
                for key in ("drops", "state", "unpaired"):
                    totals[key] += row[key]
                if row["unpaired"]:
                    check(0 < row["last_unpaired_ns"] < app["start_ns"], trial)
            totals["captures"] += 1
    check(totals["captures"] == 72, "expected two complete designs")
    return totals


def audit(root):
    manifest = load(root/"manifest.json")
    check(manifest["full"] and manifest["host"] and not manifest["status"], "full clean host run required")
    required = {(w,i,m) for w in ("worker","server") for i in range(9) for m in "ABCDE"}
    check(len(manifest["order"]) == 90 and set(map(tuple,manifest["order"])) == required, "schedule")
    for stage in "measure replay stress lower higher score demo report verify exit".split():
        check(int((root/(stage+"-status.txt")).read_text()) == 0, stage)
    check(load(root/"verified.json")["report_sha256"] == hashlib.sha256((root/"REPORT.md").read_bytes()).hexdigest(),
          "report digest")
    reference = Path(manifest["archive"])
    return dict(revision=manifest["revision"], worker=overhead(root,"worker"), server=overhead(root,"server"),
                stress=pressure(root), dashboard=dashboard(root,reference), analysis=analysis(root),
                held_out=diagnoses(root,["lower","higher"],load(root/"held-out.json")),
                reference=diagnoses(reference,["standard","moderate"],load(root/"reference.json")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("--study-captures", action="store_true", help="scan all 72 raw held-out study files")
    args = parser.parse_args()
    result = audit(args.archive)
    if args.study_captures:
        result["study_captures"] = study_captures(args.archive)
    print(json.dumps(result, indent=2, allow_nan=False))
