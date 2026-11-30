#!/usr/bin/env bash
set -u
cd "$(git rev-parse --show-toplevel)" || exit 1

run() {
  printf '\n$ %s\n' "$*"
  "$@"
  local code=$?
  printf 'exit=%s\n' "$code"
  if (( code >= 128 )); then exit "$code"; fi
  if (( code != 0 )); then failed=1; fi
}

failed=0
for venv in "$@"; do
  printf '\nEnvironment %s\n' "$venv"
  run "$venv/bin/python" -c 'import sys, pydantic, fastapi; print(sys.version); print("Pydantic", pydantic.__version__, "FastAPI", fastapi.__version__)'
  run "$venv/bin/ruff" check src/ tests/
  run "$venv/bin/mypy" --strict src/
  run "$venv/bin/pytest" -q tests/architecture/test_layer_boundaries.py
  run "$venv/bin/pytest" -q
  run "$venv/bin/python" -m jimu.contracts.verify_schemas
done
exit "$failed"
