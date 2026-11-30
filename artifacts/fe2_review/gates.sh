#!/usr/bin/env bash
set -u
cd "$(git rev-parse --show-toplevel)" || exit 1

# Record the exact committed input and refuse local overrides of gate inputs.
revision=$(git rev-parse HEAD) || exit 1
tree=$(git rev-parse HEAD^{tree}) || exit 1
gate_inputs=(src tests docs/contracts examples pyproject.toml frontend)
verify_input() {
  local changes
  changes=$(git status --porcelain --untracked-files=all -- "${gate_inputs[@]}") || exit 1
  if [[ $(git rev-parse HEAD) != "$revision" || -n "$changes" ]]; then
    printf 'Gate input changed or is dirty:\n%s\n' "$changes" >&2
    exit 1
  fi
}
verify_input
printf 'Git commit %s\nGit tree %s\n' "$revision" "$tree"
export PYTHONPATH="$PWD/src:$PWD"

run() {
  printf '\n$ %s\n' "$*"
  "$@"
  local code=$?
  printf 'exit=%s\n' "$code"
  if (( code >= 128 )); then exit "$code"; fi
  if (( code != 0 )); then failed=1; fi
  verify_input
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
