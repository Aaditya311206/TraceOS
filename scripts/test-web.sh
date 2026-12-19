#!/usr/bin/env bash
# Localhost integration against a fresh session store and an empty archive root.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
api_port=${TRACEOS_API_PORT:-18000}
ui_port=${TRACEOS_UI_PORT:-15173}
traceos_test_data=$(mktemp -d)
launcher=''
mkdir -p "$root/.traceos-results"
browser_output=$(mktemp -d "$root/.traceos-results/browser-tests.XXXXXX")
printf 'Browser artifacts: %s\n' "$browser_output"
cleanup() {
    if [[ -n "$launcher" ]]; then
        kill -TERM "$launcher" 2>/dev/null || true
        wait "$launcher" 2>/dev/null || true
    fi
    rm -r -- "$traceos_test_data"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
export TRACEOS_API_PORT="$api_port" TRACEOS_UI_PORT="$ui_port"
export TRACEOS_UI_URL="http://127.0.0.1:$ui_port"
export TRACEOS_STATE_DIR="$traceos_test_data/state" TRACEOS_RESULTS_DIR="$traceos_test_data/archives"
if [[ -n ${TRACEOS_NATIVE_RUN:-} || -n ${TRACEOS_M10_RUN:-} ]]; then
    printf '%s\n' 'Unset TRACEOS_NATIVE_RUN and TRACEOS_M10_RUN for the archive-free integration runner.' >&2
    exit 2
fi
bash scripts/dashboard.sh >"$traceos_test_data/launcher.log" 2>&1 &
launcher=$!
for ((attempt=0; attempt<120; attempt++)); do
    if curl --silent --fail --max-time 1 "$TRACEOS_UI_URL/api/health" >/dev/null; then break; fi
    if ! kill -0 "$launcher" 2>/dev/null; then break; fi
    sleep .5
done
if ! kill -0 "$launcher" 2>/dev/null || ! curl --silent --fail --max-time 2 "$TRACEOS_UI_URL/api/health" >/dev/null; then
    cat "$traceos_test_data/launcher.log" >&2
    exit 1
fi
cd frontend
export TRACEOS_EMPTY_WORKSPACE=1
pnpm exec playwright test --output "$browser_output/empty" --grep 'empty local store'
pnpm exec playwright test --output "$browser_output/live" --grep 'profile real process|all ten routes'
