#!/usr/bin/env bash
set -u

cd "$(dirname "$0")/../.." || exit 1
repo=$PWD
main_env=${FE4_PY314_ENV:-"$repo/.venv"}
compat_env=${FE4_PY27_ENV:-/tmp/jimu-ui-api-py27}
export PYTHONPATH="$repo/src:$repo"
export PYTHONUNBUFFERED=1
failed=0

run() {
  printf '\n[%s] cwd=%s $ ' "$(date -Is)" "$PWD"
  printf '%q ' "$@"
  printf '\n'
  "$@"
  local status=$?
  printf '[%s] exit=%d\n' "$(date -Is)" "$status"
  if ((status >= 128 || status == 124)) || ([[ "$1" == */pytest ]] && ((status == 2))); then
    exit "$status"
  elif ((status != 0)); then
    failed=1
  fi
}

run git show -s --format='%H %T' HEAD
run git diff --exit-code 006bf40 HEAD -- docs/contracts/frozen docs/contracts/fixtures/{wp_a1,wp_a2,wp_a345} docs/ui/jimu_v3_1_workbench.html src/jimu/{contracts,control_plane,compiler,runtime} src/jimu_host
run git diff --check 57c054a HEAD -- src tests frontend docs artifacts/fe4_r2_second
run git diff --exit-code HEAD -- src tests frontend docs
run node --version
run npm --version
(
  cd frontend || exit 1
  export JIMU_PYTHON="$main_env/bin/python"
  run npm run generate:api
  run git diff --exit-code HEAD -- openapi.json src/api
  run npm run check:api
  run npm run typecheck
  run npm run build
  run npm test
  exit "$failed"
)
frontend_status=$?
if ((frontend_status >= 128 || frontend_status == 124)); then exit "$frontend_status"; fi
if ((frontend_status != 0)); then failed=1; fi

run_python() {
  local target=$1 env_path=$2
  failed=0
  run "$env_path/bin/python" -c 'import sys, sqlite3, pydantic, fastapi, uvicorn, jimu, jimu.api.app, jimu.contracts, jimu.control_plane, jimu.compiler, jimu.runtime, jimu_host.execution_tasks; from pathlib import Path; print(sys.executable, sys.version); print("SQLite", sqlite3.sqlite_version, "Pydantic", pydantic.__version__, pydantic.__file__, "FastAPI", fastapi.__version__, "Uvicorn", uvicorn.__version__); assert pydantic.__version__ == sys.argv[1]; mods = (jimu, jimu.api.app, jimu.contracts, jimu.control_plane, jimu.compiler, jimu.runtime, jimu_host.execution_tasks); [(print(m.__name__, m.__file__)) for m in mods]; assert all(Path(m.__file__).resolve().is_relative_to(Path.cwd() / "src") for m in mods)' "$target"
  run "$env_path/bin/ruff" --version
  run "$env_path/bin/mypy" --version
  run "$env_path/bin/pytest" --version
  run "$env_path/bin/ruff" check src/ tests/
  run "$env_path/bin/mypy" --strict src/
  run "$env_path/bin/pytest" -q tests/architecture/test_layer_boundaries.py
  run "$env_path/bin/pytest" -q
  run "$env_path/bin/python" -m jimu.contracts.verify_schemas
  return "$failed"
}

if [[ ${FE4_PARALLEL_ENVS:-0} == 1 ]]; then
  gate_logs=$(mktemp -d)
  (run_python '2.14.4' "$main_env") >"$gate_logs/main.log" 2>&1 &
  main_pid=$!
  (run_python '2.7.0' "$compat_env") >"$gate_logs/compat.log" 2>&1 &
  compat_pid=$!
  printf '\nEnvironments started independently. Log directory %s\n' "$gate_logs"
  wait "$main_pid"
  main_status=$?
  wait "$compat_pid"
  compat_status=$?
  cat "$gate_logs/main.log" "$gate_logs/compat.log"
  printf '\nMain environment exit=%d, compatibility environment exit=%d\n' "$main_status" "$compat_status"
  if ((main_status >= 128 || main_status == 124 || main_status == 2)); then exit "$main_status"; fi
  if ((compat_status >= 128 || compat_status == 124 || compat_status == 2)); then exit "$compat_status"; fi
  if ((main_status != 0 || compat_status != 0)); then failed=1; fi
else
  (run_python '2.14.4' "$main_env")
  main_status=$?
  if ((main_status >= 128 || main_status == 124 || main_status == 2)); then exit "$main_status"; fi
  (run_python '2.7.0' "$compat_env")
  compat_status=$?
  if ((compat_status >= 128 || compat_status == 124 || compat_status == 2)); then exit "$compat_status"; fi
  if ((main_status != 0 || compat_status != 0)); then failed=1; fi
fi
run git diff --exit-code HEAD -- src tests frontend docs
exit "$failed"
