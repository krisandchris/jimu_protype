#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
repository="$PWD"
phase="$repository/artifacts/v3_2_stage_d_race_repair"
mode="$1"
export JIMU_REPAIR_WORK="$2"
api_port="$3"
web_port="$4"
export JIMU_REPAIR_WEB="http://127.0.0.1:$web_port"
export JIMU_PYTHON="$repository/.venv/bin/python"
export PYTHONPATH="$repository/src:$repository"
export JIMU_STAGE_C_STATE="$JIMU_REPAIR_WORK/independent-db"
mkdir -p "$JIMU_REPAIR_WORK/run"
webroot="$repository/frontend"

if [[ "$mode" == baseline ]]; then
  git archive ca696c7be3d8f511536f7ab27db2ecdcea0a0805 frontend | tar -x -C "$JIMU_REPAIR_WORK"
  webroot="$JIMU_REPAIR_WORK/frontend"
  ln -s "$repository/frontend/node_modules" "$webroot/node_modules"
fi

"$JIMU_PYTHON" artifacts/v3_2_stage_c_report_integrity/seed.py
gzip -dc "$phase/review-original/extra_seed.py.gz" > "$JIMU_REPAIR_WORK/extra_seed.py"
"$JIMU_PYTHON" "$JIMU_REPAIR_WORK/extra_seed.py"
"$JIMU_PYTHON" "$phase/fixtures.py" "$mode"
cp "$JIMU_STAGE_C_STATE/engineering.json" "$JIMU_STAGE_C_STATE/active-engineering.json"
export JIMU_ASSET_DB="$JIMU_STAGE_C_STATE/assets.sqlite"
export JIMU_OFFLINE_EVIDENCE="$JIMU_STAGE_C_STATE/rule-labels.json"
export JIMU_EVALUATION_DATASETS="$JIMU_STAGE_C_STATE/datasets.json"
export JIMU_SCENE_ENGINEERING="$JIMU_STAGE_C_STATE/active-engineering.json"
export JIMU_DEPLOYMENT_DB="$JIMU_STAGE_C_STATE/deployment.sqlite"
export JIMU_POLICY_DB="$JIMU_STAGE_C_STATE/policy.sqlite"
export JIMU_REGISTRY_FACTORY=tests.host.deployment_fixture:installed
export JIMU_TEST_DISPATCH_LOG="$JIMU_STAGE_C_STATE/dispatch.log"

running=()
cleanup() {
  local rc=$?
  if (("${#running[@]}")); then kill "${running[@]}" 2>/dev/null || true; fi
  printf '[%s] FINAL EXIT %s\n' "$(date -Is)" "$rc"
}
trap cleanup EXIT

.venv/bin/uvicorn jimu_host.workbench_app:factory --factory --host 127.0.0.1 --port "$api_port" \
  > "$JIMU_REPAIR_WORK/run/fastapi.log" 2>&1 &
running+=("$!")
(cd "$webroot" && JIMU_STAGE_C_WEB_PORT="$web_port" JIMU_STAGE_C_API="http://127.0.0.1:$api_port" \
  exec node node_modules/vite/bin/vite.js --config "$repository/artifacts/v3_2_stage_c_report_integrity/vite.config.mjs" --configLoader native) \
  > "$JIMU_REPAIR_WORK/run/vite.log" 2>&1 &
running+=("$!")
for _ in {1..80}; do
  if curl -fsS "$JIMU_REPAIR_WEB/api/v1/scenes" > /dev/null 2>&1; then break; fi
  sleep .15
done
curl -fsS "$JIMU_REPAIR_WEB/api/v1/scenes" > /dev/null

copy_review() {
  gzip -dc "$phase/review-original/$1.gz" | sed -e "s/25982/$web_port/g" \
      -e "s@'/tmp/jimu-independent-test.IYZyuo/browser/package.json'@process.env.JIMU_PLAYWRIGHT@g" \
      -e "s@'/usr/bin/google-chrome'@process.env.JIMU_CHROMIUM@g" > "$JIMU_REPAIR_WORK/$1"
}

if [[ "$mode" == baseline ]]; then
  copy_review race.mjs
  node "$JIMU_REPAIR_WORK/race.mjs"
  "$JIMU_PYTHON" "$phase/sqlite_state.py" "$JIMU_ASSET_DB" review-race \
    > "$JIMU_REPAIR_WORK/run/race-sqlite.json"
elif [[ "$mode" == repair ]]; then
  node "$phase/race.mjs"
else
  for script in independent_http.py additional_browser.mjs keyboard.mjs; do
    copy_review "$script"
  done
  "$JIMU_PYTHON" "$JIMU_REPAIR_WORK/independent_http.py"
  node "$JIMU_REPAIR_WORK/additional_browser.mjs"
  node "$JIMU_REPAIR_WORK/keyboard.mjs" "$JIMU_REPAIR_WORK/run/keyboard.json"
fi
test ! -e "$JIMU_TEST_DISPATCH_LOG"
