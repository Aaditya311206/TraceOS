#!/usr/bin/env bash
set -Eeuo pipefail
root=$(cd -- "$(dirname -- "$0")/.." && pwd)
[[ $(uname -s) == Linux ]]
build=$(mktemp -d "${TMPDIR:-/tmp}/traceos-demo.XXXXXX")
mkdir -p "$root/.traceos-results"
run=$(mktemp -d "$root/.traceos-results/demo.XXXXXX")
printf 'Demo results: %s\n' "$run/experiment"
cmake -S "$root" -B "$build" -DTRACEOS_EBPF=ON -DBUILD_TESTING=OFF -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build "$build" --parallel 2
sudo -v
python3 -B "$root/demo/experiment.py" --build "$build" --output "$run/experiment" "$@"
