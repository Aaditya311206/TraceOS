"""Compare the M6 fixture after relocating its archived capture directory."""
import json
from pathlib import Path
import sys


def verify(original_path, replay_path):
    original = json.loads(original_path.read_text())
    replay = json.loads(replay_path.read_text())
    # The archive stores absolute capture paths from the measuring machine.
    measured_root = Path(".traceos-results/m6.WUtNyO/benchmark").parts
    for cohort in original["runs"].values():
        for run in cohort:
            parts = Path(run["capture"]).parts
            root = next((i for i in range(len(parts)) if parts[i:i+len(measured_root)] == measured_root), None)
            if root is None:
                raise ValueError("Capture is outside the original M6 benchmark")
            relative = Path(*parts[root+len(measured_root):])
            if not relative.parts or ".." in relative.parts:
                raise ValueError("Invalid archived capture path")
            capture = original_path.parent.resolve() / relative
            if not capture.is_file():
                raise ValueError(f"Missing archived capture {capture}")
            run["capture"] = str(capture)
    if original != replay:
        raise ValueError("M6 regression replay mismatch")
    print("Archived M6 capture locations and all comparison fields verified.")


if __name__ == "__main__":
    verify(*(Path(path) for path in sys.argv[1:]))
