#!/usr/bin/env bash
set -Eeuo pipefail

root=$(cd -- "$(dirname -- "$0")/.." && pwd)
[[ $(uname -s) == Linux ]]
mkdir -p "$root/.traceos-results/native" "$root/build"
results=$(mktemp -d "$root/.traceos-results/native/m2-block.XXXXXX")
build=$(mktemp -d "$root/build/m2-block.XXXXXX")
printf 'Results: %s\nBuild: %s\n' "$results" "$build"

set +e
(
    set -e
    uname -sr
    printf 'Mount containing the original /tmp workload path:\n'
    findmnt --target /tmp --output TARGET,SOURCE,FSTYPE,MAJ:MIN
    cmake -S "$root" -B "$build" -DCMAKE_BUILD_TYPE=RelWithDebInfo -DTRACEOS_EBPF=ON
    cmake --build "$build" --target traceos --parallel 2
    printf 'Ubuntu may request sudo approval to attach the targeted block probes.\n'
    sudo -v
    timeout 90s python3 -B "$root/tests/test_io_network.py" "$build/traceos" "$results" --block-only
) 2>&1 | tee "$results/validation.log"
pipeline=("${PIPESTATUS[@]}")
set -e
status=${pipeline[0]}
if (( status == 0 )); then status=${pipeline[1]}; fi
printf '%s\n' "$status" > "$results/exit-status.txt"
printf 'Verification exit status: %s\n' "$status"
exit "$status"
