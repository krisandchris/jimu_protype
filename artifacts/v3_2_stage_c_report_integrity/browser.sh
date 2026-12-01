#!/usr/bin/env bash
set -eo pipefail
scripts=$(cd "$(dirname "$0")" && pwd)
candidate=$(realpath "$1")
export JIMU_STAGE_C_STATE=$(realpath "$2")
export JIMU_STAGE_C_OUTPUT=$(realpath "$3")
export PYTHONPATH="$candidate/src:$candidate"
mkdir -p "$JIMU_STAGE_C_OUTPUT"
cd "$candidate"
running=()

cleanup() {
  if (("${#running[@]}")); then
    kill "${running[@]}" 2>/dev/null || true
  fi
}
trap cleanup EXIT

start_api() {
  env JIMU_ASSET_DB="$JIMU_STAGE_C_STATE/assets.sqlite" \
    JIMU_EVALUATION_DATASETS="$JIMU_STAGE_C_STATE/datasets.json" \
    JIMU_OFFLINE_EVIDENCE="$JIMU_STAGE_C_STATE/rule-labels.json" \
    JIMU_BLOCK_EVIDENCE="$JIMU_STAGE_C_STATE/question-labels.json" \
    JIMU_SCENE_ENGINEERING="$JIMU_STAGE_C_STATE/engineering.json" \
    JIMU_DEPLOYMENT_DB="$JIMU_STAGE_C_STATE/deployment.sqlite" \
    JIMU_POLICY_DB="$JIMU_STAGE_C_STATE/policy.sqlite" \
    JIMU_REGISTRY_FACTORY=tests.host.deployment_fixture:installed \
    .venv/bin/uvicorn jimu_host.workbench_app:factory --factory --host 127.0.0.1 --port 24061 \
    > "$JIMU_STAGE_C_OUTPUT/$1.log" 2>&1 &
  api_pid=$!
  running+=("$api_pid")
}

wait_http() {
  for _ in {1..80}; do
    if curl -fsS "$1" >/dev/null 2>&1; then return; fi
    sleep 0.15
  done
  return 1
}

start_api fastapi
original_pid=$api_pid
.venv/bin/python "$scripts/repair_http.py" prepare-old
env JIMU_ASSET_DB="$JIMU_STAGE_C_STATE/pre-report.sqlite" \
  JIMU_OFFLINE_EVIDENCE="$JIMU_STAGE_C_STATE/rule-labels.json" \
  .venv/bin/uvicorn jimu_host.workbench_app:factory --factory --host 127.0.0.1 --port 24066 \
  > "$JIMU_STAGE_C_OUTPUT/fastapi-pre-report.log" 2>&1 &
running+=("$!")
.venv/bin/python -c 'import os; from pathlib import Path; from jimu.control_plane import AssetLibrary; AssetLibrary(Path(os.environ["JIMU_STAGE_C_STATE"]) / "unconfigured.sqlite")'
env -u JIMU_EVALUATION_DATASETS -u JIMU_OFFLINE_EVIDENCE -u JIMU_BLOCK_EVIDENCE \
  -u JIMU_REGISTRY_FACTORY JIMU_ASSET_DB="$JIMU_STAGE_C_STATE/unconfigured.sqlite" \
  .venv/bin/uvicorn jimu_host.workbench_app:factory --factory --host 127.0.0.1 --port 24065 \
  > "$JIMU_STAGE_C_OUTPUT/fastapi-unconfigured.log" 2>&1 &
running+=("$!")
.venv/bin/python -m http.server 24063 --bind 127.0.0.1 --directory docs/ui \
  > "$JIMU_STAGE_C_OUTPUT/prototype.log" 2>&1 &
running+=("$!")
(cd "$candidate/frontend" && exec node node_modules/vite/bin/vite.js --config "$scripts/vite.config.mjs") \
  > "$JIMU_STAGE_C_OUTPUT/vite.log" 2>&1 &
running+=("$!")
(cd "$candidate/frontend" && JIMU_STAGE_C_WEB_PORT=24064 JIMU_STAGE_C_API=http://127.0.0.1:24065 \
  exec node node_modules/vite/bin/vite.js --config "$scripts/vite.config.mjs") \
  > "$JIMU_STAGE_C_OUTPUT/vite-unconfigured.log" 2>&1 &
running+=("$!")

wait_http http://127.0.0.1:24062/api/v1/evaluation-datasets
wait_http http://127.0.0.1:24064/api/v1/evaluation-datasets
wait_http http://127.0.0.1:24063/jimu_v3_2_workbench.html
printf '[%s] RUN node browser.mjs\n' "$(date -Is)"
status=0
node "$scripts/browser.mjs" || status=$?
printf '[%s] EXIT %s\n' "$(date -Is)" "$status"
if ((status)); then exit "$status"; fi

wait_http http://127.0.0.1:24066/openapi.json
printf '[%s] RUN python repair_http.py\n' "$(date -Is)"
.venv/bin/python "$scripts/repair_http.py" || status=$?
printf '[%s] EXIT %s\n' "$(date -Is)" "$status"
if ((status)); then exit "$status"; fi
printf '[%s] RUN python admission_replay.py\n' "$(date -Is)"
.venv/bin/python "$scripts/admission_replay.py" || status=$?
printf '[%s] EXIT %s\n' "$(date -Is)" "$status"
if ((status)); then exit "$status"; fi
printf '[%s] RUN node source_views.mjs question\n' "$(date -Is)"
node "$scripts/source_views.mjs" question || status=$?
printf '[%s] EXIT %s\n' "$(date -Is)" "$status"
if ((status)); then exit "$status"; fi

kill "$original_pid"
wait "$original_pid" || test "$?" -eq 143
mv "$JIMU_STAGE_C_STATE/rule-labels.json" "$JIMU_STAGE_C_STATE/rule-labels.detached.json"
start_api fastapi-restarted
wait_http http://127.0.0.1:24062/api/v1/evaluation-reports?kind=rule
printf '{"original":%d,"restarted":%d,"removed_source":"rule-labels.json","verified_at":"%s"}\n' \
  "$original_pid" "$api_pid" "$(date -Is)" > "$JIMU_STAGE_C_OUTPUT/api-processes.json"
printf '[%s] RUN node restart.mjs\n' "$(date -Is)"
node "$scripts/restart.mjs" || status=$?
printf '[%s] EXIT %s\n' "$(date -Is)" "$status"
if ((status)); then exit "$status"; fi
printf '[%s] RUN node source_views.mjs rule\n' "$(date -Is)"
node "$scripts/source_views.mjs" rule || status=$?
printf '[%s] EXIT %s\n' "$(date -Is)" "$status"
bash "$scripts/report_browser.sh" "$candidate" "$JIMU_STAGE_C_STATE" "$JIMU_STAGE_C_OUTPUT"
