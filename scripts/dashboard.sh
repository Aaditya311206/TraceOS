#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
api_port=${TRACEOS_API_PORT:-8000}
ui_port=${TRACEOS_UI_PORT:-5173}
venv=${TRACEOS_API_VENV:-"$root/build/dashboard-venv"}
export TRACEOS_CLI=${TRACEOS_CLI:-"$root/build/dashboard-cli/traceos"}
export TRACEOS_API_TARGET="http://127.0.0.1:$api_port"
command -v pnpm >/dev/null || { echo 'Install pnpm before starting the dashboard.' >&2; exit 1; }
if [[ ! -x "$TRACEOS_CLI" ]]; then
    cmake -S . -B build/dashboard-cli -DCMAKE_BUILD_TYPE=RelWithDebInfo -DTRACEOS_EBPF=${TRACEOS_BUILD_EBPF:-OFF}
    cmake --build build/dashboard-cli -j "${TRACEOS_BUILD_JOBS:-2}"
fi
if [[ ! -x "$venv/bin/python" ]]; then
    python3 -m venv "$venv"
fi
if ! "$venv/bin/python" -c 'import fastapi, uvicorn' >/dev/null 2>&1; then
    "$venv/bin/python" -m pip install -r backend/requirements.txt
fi
pnpm --dir frontend install --frozen-lockfile --ignore-scripts --store-dir "$root/build/pnpm-store"
children=()
cleanup() {
    trap - EXIT INT TERM
    if (( ${#children[@]} )); then
        kill "${children[@]}" 2>/dev/null || true
        wait "${children[@]}" 2>/dev/null || true
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"$venv/bin/python" -m uvicorn backend.app:app --host 127.0.0.1 --port "$api_port" &
children+=("$!")
frontend/node_modules/.bin/vite frontend --config frontend/vite.config.ts --host 127.0.0.1 --port "$ui_port" --strictPort &
children+=("$!")
printf 'TraceOS dashboard: http://127.0.0.1:%s\nAPI OpenAPI docs: http://127.0.0.1:%s/docs\n' "$ui_port" "$api_port"
wait -n "${children[@]}"
