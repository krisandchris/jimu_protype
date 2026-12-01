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
status=0

cleanup() {
  if (("${#running[@]}")); then
    kill "${running[@]}" 2>/dev/null || true
  fi
}
trap cleanup EXIT
wait_http() {
  for _ in {1..80}; do
    if curl -fsS "$1" >/dev/null 2>&1; then return; fi
    sleep 0.15
  done
  return 1
}
printf '[%s] RUN python report_integrity_replay.py prepare\n' "$(date -Is)"
.venv/bin/python "$scripts/report_integrity_replay.py" prepare || status=$?
printf '[%s] EXIT %s\n' "$(date -Is)" "$status"
if ((status)); then exit "$status"; fi
replay="$JIMU_STAGE_C_STATE/report-replay"
env JIMU_ASSET_DB="$replay/assets.sqlite" \
    JIMU_EVALUATION_DATASETS="$replay/datasets.json" \
    JIMU_OFFLINE_EVIDENCE="$replay/rule-labels-removed.json" \
    JIMU_BLOCK_EVIDENCE="$replay/question-labels.json" \
    JIMU_SCENE_ENGINEERING="$replay/engineering.json" \
    JIMU_DEPLOYMENT_DB="$replay/deployment.sqlite" \
    JIMU_POLICY_DB="$replay/policy.sqlite" \
    JIMU_REGISTRY_FACTORY=tests.host.deployment_fixture:installed \
    .venv/bin/uvicorn jimu_host.workbench_app:factory --factory --host 127.0.0.1 --port 24067 \
    > "$JIMU_STAGE_C_OUTPUT/fastapi-report-replay.log" 2>&1 &
running+=("$!")
(cd "$candidate/frontend" && JIMU_STAGE_C_WEB_PORT=24068 JIMU_STAGE_C_API=http://127.0.0.1:24067 \
  exec node node_modules/vite/bin/vite.js --config "$scripts/vite.config.mjs") \
  > "$JIMU_STAGE_C_OUTPUT/vite-report-replay.log" 2>&1 &
running+=("$!")
wait_http http://127.0.0.1:24068/api/v1/evaluation-reports?kind=rule
printf '[%s] RUN python report_integrity_replay.py and nested Chromium report_integrity_views.mjs\n' "$(date -Is)"
.venv/bin/python "$scripts/report_integrity_replay.py" || status=$?
printf '[%s] EXIT %s\n' "$(date -Is)" "$status"
exit "$status"
