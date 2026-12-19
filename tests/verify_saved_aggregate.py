"""Validate saved real telemetry, independently of live collection."""
import json
import subprocess
import sys
from pathlib import Path


def main():
    inputs, results = map(Path, sys.argv[1:3])
    command = sys.argv[3:]
    fixtures = (
        ("procfs", "m1-normal.X2ZtG2/workload.ndjson", "--procfs", None, None),
        ("scheduler", "m2.6xpvDR/scheduler.ndjson", "--kernel", "scheduler", 64),
        ("syscalls", "m2.6xpvDR/syscalls-tgid.ndjson", "--kernel", "syscalls", 468),
        ("pressure", "m2.6xpvDR/ring-pressure.ndjson", "--kernel", "syscalls", 19028),
        ("tcp", "m2-io.4teio2/tcp-loopback.ndjson", "--kernel", "tcp", 513),
        ("block", "m2-block.P7x94R/block-direct.ndjson", "--kernel", "block", 256),
    )
    for name, relative, flag, family, count in fixtures:
        source = inputs / relative
        output = results / f"aggregate-{name}.ndjson"
        with output.open("w", encoding="utf-8") as handle:
            subprocess.run(command + [flag, str(source), "--window-ms", "60000"], stdout=handle, check=True)
        records = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
        assert not records[0]["aligned_captures"]
        stats = records[-1]["inputs"][0]
        assert stats["ended"], name
        if family:
            outcome = stats["families"][family]
            assert outcome["accepted"] == count and outcome["loss"]["received"] == count, outcome
            assert outcome["loss"]["ring_drops"] == (100988 if name == "pressure" else 0), outcome
        processes = [row for record in records if record["type"] == "window"
                     for row in record["entities"] if row["tid"] is None]
        if name == "procfs":
            assert len(processes) == 2 and any(p["procfs"]["counters"]["cpu_ticks"]["delta"] > 0
                                              for p in processes)
        if name == "scheduler":
            assert processes[0]["scheduler"]["runnable_wait"]["count"] == 20
        if name == "syscalls":
            assert processes[0]["syscalls"]["by_number"]["110"]["completions"] == 400
        if name == "pressure":
            assert outcome["coverage"] == "degraded"
        if name == "block":
            service = processes[0]["block"]["service_latency"]
            assert service["count"] == 128 and processes[0]["block"]["completed_operations"] == {"read": 64, "write": 64}
            durations = sorted(row["duration_ns"] for line in source.read_text(encoding="utf-8").splitlines()
                               if (row := json.loads(line)).get("event") == "block_complete")
            for p in (50, 95, 99):
                expected = durations[(len(durations)*p + 99)//100 - 1]
                assert service[f"p{p}"]["lower_ns"] <= expected <= service[f"p{p}"]["upper_ns"]
        if name == "tcp":
            assert processes[0]["tcp"]["observations"] == 513
            assert processes[0]["tcp"]["unique_retransmit_count"] is None
        print(f"Saved {name}: verified" + (f" ({count} kernel events)" if family else ""), flush=True)


if __name__ == "__main__":
    main()
