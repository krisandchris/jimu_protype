#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
export PYTHONPATH="$PWD/src:$PWD"
export JIMU_STAGE_E_STATE="$(realpath "$1")/state"
export JIMU_STAGE_E_OUTPUT="$(realpath "$1")/browser"
export JIMU_STAGE_C_STATE="$JIMU_STAGE_E_STATE"
export JIMU_EXECUTION_TEST_COUNTS="$JIMU_STAGE_E_STATE/runtime-dispatch.txt"
mkdir -p "$JIMU_STAGE_E_OUTPUT"
.venv/bin/python artifacts/v3_2_stage_c_report_integrity/seed.py
.venv/bin/python artifacts/v3_2_stage_e/controlled.py runtime
node artifacts/v3_2_stage_e/browser.mjs
