#!/usr/bin/env bash
set -eo pipefail
phase_work=$(cd "$(dirname "$0")" && pwd)
repo=$(cat "$phase_work/repo-path")
candidate="$phase_work/candidate"
tree=$(cat "$phase_work/product-tree")
parent=$(cat "$phase_work/product-parent")
cd "$candidate"
export PATH="$candidate/.venv/bin:$PATH"
export PYTHONPATH="$candidate/src:$candidate"
export JIMU_PYTHON="$candidate/.venv/bin/python"

verify_bytes() {
  GIT_INDEX_FILE="$phase_work/gated-index" git --git-dir="$repo/.git" --work-tree="$candidate" diff --exit-code
}

run() {
  printf '\n[%s] RUN ' "$(date -Is)"
  printf '%q ' "$@"
  printf '\n'
  local rc=0
  "$@" || rc=$?
  printf '[%s] EXIT %s\n' "$(date -Is)" "$rc"
  return "$rc"
}

trap 'rc=$?; printf "[%s] FINAL EXIT %s\n" "$(date -Is)" "$rc"; printf "%s\n" "$rc" > "$phase_work/gates.exit"' EXIT
printf 'parent=%s\nproduct_tree=%s\n' "$parent" "$tree"
run verify_bytes
run python -c 'import sys, pydantic, fastapi, jimu; print(sys.version); print(pydantic.__version__, fastapi.__version__, jimu.__file__)'
run node --version
run ruff check src/ tests/
run mypy --strict src/
run pytest -q tests/architecture/test_layer_boundaries.py
run pytest -q
run python -m jimu.contracts.verify_schemas
cd frontend
run npm run generate:api
run verify_bytes
run npm run check:api
run npm run typecheck
run npm run build
run npm test
run npm test -- src/capabilities/Center.test.tsx
run npm test -- src/algorithm/Algorithm.test.tsx
run npm test -- src/Shell.test.tsx src/validation/Evaluation.test.tsx
run verify_bytes
