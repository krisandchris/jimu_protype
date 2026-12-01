#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
phase_dir="$PWD/artifacts/v3_2_stage_d"
export PYTHONPATH="$PWD/src:$PWD"
export JIMU_STAGE_D_STATE=$(mktemp -d "$1/restart-state.XXXXXX")
export JIMU_STAGE_D_OUTPUT="$1/browser"
cp -a "$1/state/." "$JIMU_STAGE_D_STATE/"
.venv/bin/python "$phase_dir/projection_configs.py" "$JIMU_STAGE_D_STATE"
.venv/bin/python -c 'import sys; from jimu.control_plane import AssetLibrary; AssetLibrary(sys.argv[1])' "$JIMU_STAGE_D_STATE/empty.sqlite"

api_pid=""
web_pid=""
cleanup() {
  local rc=$?
  for process in "$api_pid" "$web_pid"; do
    if [[ -n "$process" ]]; then kill "$process" 2>/dev/null || true; fi
  done
  printf '[%s] FINAL EXIT %s\n' "$(date -Is)" "$rc"
}
trap cleanup EXIT

(cd frontend && JIMU_STAGE_C_WEB_PORT=24887 JIMU_STAGE_C_API=http://127.0.0.1:24886 \
  exec node node_modules/vite/bin/vite.js --config ../artifacts/v3_2_stage_c_report_integrity/vite.config.mjs) \
  > "$JIMU_STAGE_D_OUTPUT/replay-vite.log" 2>&1 &
web_pid=$!

export JIMU_ASSET_DB="$JIMU_STAGE_D_STATE/assets.sqlite"
export JIMU_OFFLINE_EVIDENCE="$JIMU_STAGE_D_STATE/rule-labels.json"
export JIMU_EVALUATION_DATASETS="$JIMU_STAGE_D_STATE/datasets.json"
export JIMU_SCENE_ENGINEERING="$JIMU_STAGE_D_STATE/active-engineering.json"
export JIMU_DEPLOYMENT_DB="$JIMU_STAGE_D_STATE/deployment.sqlite"
export JIMU_POLICY_DB="$JIMU_STAGE_D_STATE/policy.sqlite"

boot() {
  .venv/bin/uvicorn jimu_host.workbench_app:factory --factory --host 127.0.0.1 --port 24886 \
    > "$JIMU_STAGE_D_OUTPUT/replay-fastapi-$1.log" 2>&1 &
  api_pid=$!
  for _ in {1..90}; do
    if curl -fsS http://127.0.0.1:24887/api/v1/scenes > /dev/null 2>&1; then return; fi
    sleep 0.1
  done
  return 1
}

boot restart
printf '[%s] RUN node source_replay.mjs restart\n' "$(date -Is)"
node "$phase_dir/source_replay.mjs" restart
kill "$api_pid"
wait "$api_pid" || true
api_pid=""
unset JIMU_OFFLINE_EVIDENCE JIMU_EVALUATION_DATASETS JIMU_SCENE_ENGINEERING JIMU_DEPLOYMENT_DB JIMU_POLICY_DB
export JIMU_ASSET_DB="$JIMU_STAGE_D_STATE/empty.sqlite"
boot empty
printf '[%s] RUN node source_replay.mjs empty\n' "$(date -Is)"
node "$phase_dir/source_replay.mjs" empty
