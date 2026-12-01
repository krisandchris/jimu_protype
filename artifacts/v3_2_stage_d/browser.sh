#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
phase_dir="$PWD/artifacts/v3_2_stage_d"
export JIMU_STAGE_D_STATE="$1/state"
export JIMU_STAGE_D_OUTPUT="$1/browser"
export PYTHONPATH="$PWD/src:$PWD"
export JIMU_STAGE_C_STATE="$JIMU_STAGE_D_STATE"
mkdir -p "$JIMU_STAGE_D_OUTPUT"
.venv/bin/python artifacts/v3_2_stage_c_report_integrity/seed.py

running=()
cleanup() {
  local rc=$?
  if (("${#running[@]}")); then kill "${running[@]}" 2>/dev/null || true; fi
  printf '[%s] FINAL EXIT %s\n' "$(date -Is)" "$rc"
}
trap cleanup EXIT

export JIMU_ASSET_DB="$JIMU_STAGE_D_STATE/assets.sqlite"
export JIMU_OFFLINE_EVIDENCE="$JIMU_STAGE_D_STATE/rule-labels.json"
export JIMU_EVALUATION_DATASETS="$JIMU_STAGE_D_STATE/datasets.json"
export JIMU_SCENE_ENGINEERING="$JIMU_STAGE_D_STATE/active-engineering.json"
export JIMU_DEPLOYMENT_DB="$JIMU_STAGE_D_STATE/deployment.sqlite"
export JIMU_POLICY_DB="$JIMU_STAGE_D_STATE/policy.sqlite"
export JIMU_REGISTRY_FACTORY=tests.host.deployment_fixture:installed
export JIMU_TEST_DISPATCH_LOG="$JIMU_STAGE_D_STATE/dispatch.log"

.venv/bin/uvicorn jimu_host.workbench_app:factory --factory --host 127.0.0.1 --port 24881 \
  > "$JIMU_STAGE_D_OUTPUT/fastapi.log" 2>&1 &
running+=("$!")
(cd frontend && JIMU_STAGE_C_WEB_PORT=24882 JIMU_STAGE_C_API=http://127.0.0.1:24881 \
  exec node node_modules/vite/bin/vite.js --config ../artifacts/v3_2_stage_c_report_integrity/vite.config.mjs) \
  > "$JIMU_STAGE_D_OUTPUT/vite.log" 2>&1 &
running+=("$!")
.venv/bin/python -m http.server 24883 --bind 127.0.0.1 --directory docs/ui \
  > "$JIMU_STAGE_D_OUTPUT/prototype.log" 2>&1 &
running+=("$!")

for url in http://127.0.0.1:24882/api/v1/scenes http://127.0.0.1:24883/jimu_v3_2_workbench.html; do
  for _ in {1..90}; do
    if curl -fsS "$url" > /dev/null 2>&1; then break; fi
    sleep 0.1
  done
  curl -fsS "$url" > /dev/null
done

printf '[%s] RUN node %s/browser.mjs\n' "$(date -Is)" "$phase_dir"
node "$phase_dir/browser.mjs"
printf '[%s] RUN python %s/database.py\n' "$(date -Is)" "$phase_dir"
.venv/bin/python "$phase_dir/database.py"
test ! -e "$JIMU_TEST_DISPATCH_LOG"
