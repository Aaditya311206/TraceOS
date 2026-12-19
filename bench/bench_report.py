"""Deterministic pairing and reports. No inference across different workloads."""
import json
import math
from pathlib import Path
from statistics import median
import sys

from workloads import read, require, save


def change(a, b, metric):
    if a is None or b is None or a <= 0 or b < 0 or not all(map(math.isfinite, (a,b))):
        return None
    return 100*((a-b) if metric=="throughput" else (b-a))/a


def spread(values):
    x = sorted(v for v in values if v is not None)
    if not x:
        return dict(n=0, median=None, mad=None, interval=None)
    mid = median(x)
    # Distribution-free interval for a population median via binomial order statistics.
    n = len(x)
    k = max((i for i in range(n//2) if 2*sum(math.comb(n,j) for j in range(i+1)) <= .05*2**n), default=None)
    return dict(n=n, median=mid, mad=median(abs(v-mid) for v in x),
                interval=None if k is None else [x[k],x[-k-1]])


def paired(rows, workload, baseline, mode, metric):
    blocks = {}
    for r in rows:
        if r["workload"] != workload or r["warmup"] or r["mode"] not in (baseline,mode):
            continue
        pair = blocks.setdefault(r["block"],{})
        require(r["mode"] not in pair, "duplicate trial")
        pair[r["mode"]] = r.get(metric) if r["valid"] else None
    effects = {str(b):change(p.get(baseline),p.get(mode),metric) for b,p in sorted(blocks.items())}
    return dict(spread(effects.values()), pairs=effects)


def summary(rows):
    result = {}
    for workload in ("worker","server"):
        metrics = ["throughput"] + ([] if workload=="worker" else ["p50_ns","p95_ns","p99_ns"])
        pairs = {b+"-"+a:{m:paired(rows,workload,a,b,m) for m in metrics} for a,b in
                 [("A","B"),("A","C"),("A","D"),("A","E"),("D","E")]}
        modes = {}
        for mode in "ABCDE":
            subset = [r for r in rows if r["workload"]==workload and r["mode"]==mode
                      and r["valid"] and not r["warmup"]]
            if not subset:
                continue
            roles = sorted({k for r in subset for k in r["resources"]})
            resources = {k:{m:spread(r["resources"].get(k,{}).get(m) for r in subset)
                            for m in ("cpu_pct","rss","pss")} for k in roles}
            fields = ["completed"] + ([] if workload=="worker" else ["offered","attempted","wrong_replies","missed_slots","failed"])
            modes[mode] = dict(n=len(subset), totals={k:sum(r[k] for r in subset) for k in fields},
                               resources=resources, **{m:spread(r.get(m) for r in subset) for m in metrics})
        result[workload] = dict(modes=modes, comparisons=pairs)
    return result


def fmt(v):
    return "—" if v is None else f"{v:.3f}"


def report(root):
    config = read(root/"manifest.json")
    rows = []
    for workload,b,m in config["order"]:
        file = root/f"{workload}-{b}-{m}"/"trial.json"
        row = read(file) if file.exists() else dict(valid=False,error="missing",block=b,workload=workload,mode=m,warmup=b==0)
        require((row["workload"],row["block"],row["mode"],row["warmup"])==(workload,b,m,b==0), "trial path mismatch")
        rows.append(row)
    result = summary(rows)
    save(root/"summary.json", result)
    lines = ["# TraceOS measurements", "", config["revision"], "",
             "Paired percent throughput loss or latency increase. Median, MAD and conservative 95% median interval. "
             "Warm-ups excluded. Missing pairs omitted per metric. See BENCHMARKS.md for assumptions.", "",
             "| Workload | Mode minus reference | Metric | Pairs | Median | MAD | Interval |",
             "|---|---|---|---:|---:|---:|---|"]
    for w, s in result.items():
        for pair, metrics in s["comparisons"].items():
            for m,v in metrics.items():
                interval = " to ".join(map(fmt,v["interval"])) if v["interval"] else "—"
                lines.append(f"|{w}|{pair}|{m}|{v['n']}|{fmt(v['median'])}|{fmt(v['mad'])}|{interval}|")
    lines.extend(["", "## Component medians", "", "| Workload | Mode | Process tree | CPU % of one core | PSS bytes |",
                  "|---|---|---|---:|---:|"])
    for w,s in result.items():
        for m,values in s["modes"].items():
            for k,r in values["resources"].items():
                lines.append(f"|{w}|{m}|{k}|{fmt(r['cpu_pct']['median'])}|{fmt(r['pss']['median'])}|")
    lines.extend(["", "## Workload outcomes", "", "| Workload | Mode | Runs | Median/s | Median p50 / p95 / p99 (ns) | Counts |",
                  "|---|---|---:|---:|---|---|"])
    for w,s in result.items():
        for m,v in s["modes"].items():
            times = " / ".join(fmt(v[k]["median"]) for k in ("p50_ns","p95_ns","p99_ns") if k in v)
            counts = ", ".join(f"{n} {k}" for k,n in v["totals"].items())
            lines.append(f"|{w}|{m}|{v['n']}|{fmt(v['throughput']['median'])}|{times or '—'}|{counts}|")
    lines += ["", "## Exclusions and scope", ""]
    lines += [f"- {r['workload']} block {r['block']} {r['mode']} {r['error']}" for r in rows if not r["valid"]]
    if not config["host"]:
        lines.append("- Unprivileged run. C, fresh probe stress, held-out diagnostics and privileged demo pending.")
    for name in ("reference","held-out","dashboard","stress","archive-loss"):
        path = root/(name+".json")
        if path.exists():
            data = read(path)
            lines += ["", "## "+name, ""]
            if name in ("reference","held-out"):
                for k,s in [("phase",data["phase"]),("window",data["windows"]),("peer",data["peer_pacing"]),*data["by_design"].items()]:
                    lines.append(f"- {k} {s['counts']}, qualified {s['qualified']}/{s['total']}, precision {fmt(s['precision'])}, "
                                 f"recall {fmt(s['recall_among_qualified'])}, correctness {fmt(s['correctness_among_qualified'])}")
            elif name=="dashboard":
                lines.extend([str(data["sse"]), "", str(data["timeline"])])
            else:
                rates = {}
                for case,capture in data.items():
                    for k,f in capture["families"].items():
                        if f["observed"] and not any(f[key] for key in ("ring_drops","state_failures","unpaired_exits","delivery_gap","file_gap")):
                            rates[k] = max(rates.get(k,0),f["events_s"])
                        lines.append(f"- {case} {k} {capture['seconds']:.3f} s, {f['events_s']:.1f} events/s, "
                                     f"{f['emitted']} emitted, {f['received']} received, {f['ring_drops']}/{f['attempts']} "
                                     f"ring drops, {f['state_failures']} state failures, {f['unpaired_exits']} unpaired")
                lines.append("")
                lines.append("Highest observed whole-capture events/s by family with activity and no reported loss, unpaired records or delivery gaps in this set. No capacity inference.")
                lines.extend(f"- {family} {rate:.1f}" for family,rate in sorted(rates.items()))
    lines += ["", "## Offline CLI timing", ""]
    for size in ("small","medium","large"):
        path = root/size/"timing.json"
        if path.exists():
            for verb,t in read(path).items():
                lines.append(f"- {size} {verb} {t['events']} source events, {t['bytes']} input bytes, "
                             f"{t['seconds']} s, {t['max_rss_kib']} KiB peak RSS")
    (root/"REPORT.md").write_text("\n".join(lines)+"\n")


if __name__=="__main__":
    report(Path(sys.argv[1]))
