#!/usr/bin/env bash
set -Eeuo pipefail
root=$(cd -- "$(dirname -- "$0")/.." && pwd)
[[ $(uname -s) == Linux ]]
results=$(mktemp -d "$root/.traceos-results/m7.XXXXXX")
build=$(mktemp -d "${TMPDIR:-/tmp}/traceos-m7.XXXXXX")
export TRACEOS_TEST_ARTIFACTS="$results/procfs-regression"
printf 'Results: %s\nBuild: %s\n' "$results" "$build"
set +e
(
    set -e
    uname -sr
    cmake -S "$root" -B "$build" -DCMAKE_BUILD_TYPE=RelWithDebInfo -DTRACEOS_EBPF=ON
    cmake --build "$build" --parallel 2
    ctest --test-dir "$build" --output-on-failure
    saved="$root/.traceos-results/m6.WUtNyO/benchmark"
    "$build/traceos" compare --series "$saved/healthy.json" "$saved/contended.json" --json > "$results/m6-replay.json"
    python3 -B "$root/tests/verify_m6_replay.py" "$saved/comparison.json" "$results/m6-replay.json"
    sudo -v
    python3 -B "$root/demo/experiment.py" --build "$build" --output "$results/experiment"
) 2>&1 | tee "$results/validation.log"
pipeline=("${PIPESTATUS[@]}")
set -e
status=${pipeline[0]}
if (( status == 0 )); then status=${pipeline[1]}; fi
printf '%s\n' "$status" > "$results/exit-status.txt"
printf 'Verification exit status: %s\n' "$status"
exit "$status"
