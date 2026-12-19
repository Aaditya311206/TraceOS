"""Run detection over actual saved WSL2 aggregates and check evidence guards."""
import json
from pathlib import Path
import subprocess
import sys


def main():
    inputs, results = map(Path, sys.argv[1:3])
    command = sys.argv[3:]
    for label in ("procfs", "scheduler", "syscalls", "pressure", "tcp", "block", "joint"):
        target = results / f"detect-saved-{label}.ndjson"
        with target.open("w", encoding="utf-8") as handle:
            subprocess.run(command + [str(inputs / f"aggregate-{label}.ndjson"), "--json"],
                           stdout=handle, check=True)
        rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
        assert rows[0]["schema"] == "traceos.detection" and rows[-1]["type"] == "detection_end"
        findings = [row for row in rows if row["type"] == "finding"]
        assert not any(row["category"] in ("sustained_degradation", "tcp_retransmissions", "cpu_contention")
                       for row in findings), (label, findings)
        if label == "pressure":
            syscalls = rows[0]["source_completeness"][0]["families"]["syscalls"]
            assert syscalls["coverage"] == "degraded" and syscalls["loss"]["ring_drops"] == 100988
            assert all(item["evidence_quality"]["grade"] == "limited" for item in findings)
        print(f"Saved real {label} aggregate: {len(findings)} findings under defaults; evidence guards passed.")
    limits = results / "saved-block-thresholds.json"
    limits.write_text('{"block_p95_ms":0.001}\n', encoding="utf-8")
    forced = subprocess.check_output(command + [str(inputs / "aggregate-block.ndjson"), "--json",
                                                "--thresholds", str(limits)], text=True)
    result = [json.loads(line) for line in forced.splitlines()]
    block, = [row for row in result if row.get("category") == "block_latency"]
    assert any(item["value"] == 128 for item in block["measurements"] if item["name"] == "completed_block_requests")
    (results / "detect-saved-block-sensitivity.ndjson").write_text(forced, encoding="utf-8")
    print("Saved block threshold sensitivity: one real-measurement finding at the deliberately low test threshold.")


if __name__ == "__main__":
    main()
