#!/usr/bin/env bash
# Run all specifically authorized candidate gates, with no timeout or retries.
set -u
cd "$(git rev-parse --show-toplevel)" || exit 1
candidate="${1:?product candidate SHA required}"
main_env="${2:?Pydantic 2.14.4 venv bin path required}"
compat_env="${3:?Pydantic 2.7.0 venv bin path required}"
if ! git merge-base --is-ancestor "$candidate" HEAD || ! git diff --quiet "$candidate" -- frontend src tests; then
  printf 'Product tree differs from candidate %s\n' "$candidate"
  exit 1
fi
export PYTHONPATH="$PWD/src:$PWD"
export JIMU_PYTHON="$main_env/python"
failure=0

run() {
  printf '\n[%s] %s $ ' "$(date -Is)" "$PWD"
  printf '%q' "$1"
  if [[ "$#" -gt 1 ]]; then printf ' %q' "${@:2}"; fi
  printf '\n'
  "$@"
  local rc=$?
  printf '[%s] exit=%d\n' "$(date -Is)" "$rc"
  if [[ "$rc" -ge 128 || "$rc" -eq 124 || ("$rc" -eq 2 && "$1" == */pytest) ]]; then
    printf 'Circuit breaker. Keep the last output above and request authorization before retrying.\n'
    exit "$rc"
  fi
  if [[ "$rc" -ne 0 ]]; then failure=1; fi
}

printf 'Candidate %s\n' "$candidate"
(
  cd frontend || exit 1
  run npm run generate:api
  run git diff --exit-code -- openapi.json src/api/schema.d.ts src/api/client.ts
  run npm run typecheck
  run npm run build
  run npm test
  exit "$failure"
)
frontend_rc=$?
if [[ "$frontend_rc" -ge 128 || "$frontend_rc" -eq 124 ]]; then exit "$frontend_rc"; fi
if [[ "$frontend_rc" -ne 0 ]]; then failure=1; fi
for env in "$main_env" "$compat_env"; do
  run "$env/python" -c 'import pydantic, jimu.api.app; print(pydantic.__version__, pydantic.__file__, jimu.api.app.__file__)'
  run "$env/ruff" check src/ tests/
  run "$env/mypy" --strict src/
  run "$env/pytest" -q tests/architecture/test_layer_boundaries.py
  run "$env/pytest" -q
  run "$env/python" -m jimu.contracts.verify_schemas
done
exit "$failure"
