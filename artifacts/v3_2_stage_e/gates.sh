#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
export PATH="$PWD/.venv/bin:$PATH"
export JIMU_PYTHON="$PWD/.venv/bin/python"

run() {
  printf '\n[%s] RUN' "$(date -Is)"
  printf ' %q' "$@"
  printf '\n'
  local rc=0
  "$@" || rc=$?
  printf '[%s] EXIT %s\n' "$(date -Is)" "$rc"
  return "$rc"
}

trap 'printf "[%s] FINAL EXIT %s\n" "$(date -Is)" "$?"' EXIT
run git write-tree
run git diff --quiet
run ruff check src/ tests/
run mypy --strict src/
run pytest -q tests/architecture/test_layer_boundaries.py
run pytest -q
run python -m jimu.contracts.verify_schemas
cd frontend
run npm run generate:api
run npm run check:api
run npm run typecheck
run npm run build
run npm test
run npm test -- src/capabilities/Center.test.tsx src/Shell.test.tsx src/inspection/Impact.test.tsx
run git diff --quiet
run git write-tree
