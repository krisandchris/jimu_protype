#!/usr/bin/env bash
set -e
state=$1
export JIMU_ASSET_DB="$state/library.sqlite"
export JIMU_DEPLOYMENT_DB="$state/deployment.sqlite"
export JIMU_POLICY_DB="$state/policy.sqlite"
export JIMU_OPERATIONS_DB="$state/operations.sqlite"
export JIMU_EXECUTION_ARCHIVE="$state/archive"
export JIMU_EXECUTION_INDEX="$state/index.json"
export JIMU_OFFLINE_EVIDENCE="$state/evaluation.json"
export JIMU_BLOCK_EVIDENCE="$state/block-evidence.json"
export JIMU_EVALUATION_DATASETS="$state/datasets.json"
export JIMU_SCENE_ENGINEERING="$state/engineering.json"
export JIMU_DEV_PORT=23941
exec .venv/bin/python frontend/scripts/local-api.py
