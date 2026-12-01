#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
phase_dir="$PWD/artifacts/v3_2_stage_d"
stage_output="$1"
mkdir -p "$stage_output"
export PYTHONPATH="$PWD/src:$PWD"

cases=(
  tests/api/test_scene_management.py
  tests/api/test_evaluation_reports.py::test_release_and_install_keep_selected_report
  tests/host/test_deployment_registry.py::test_legacy_bundle_remains_queryable_and_runtime_rejects_binding
  tests/runtime/test_graph_admission.py::test_b02_degraded_policy_and_optional_hook
  tests/runtime/test_graph_observations.py::test_x04_zero_reconciliation_and_clean_frames
  tests/runtime/test_graph_observations.py::test_b05_retry_consumes_only_final_joint_observation
  tests/host/test_grounding_projection.py::test_grounding_archives_the_native_failure_and_reports_unavailable_rebind
  tests/host/test_parking_observation.py::test_offline_joint_observation_physical_replay_and_no_tools
  tests/host/test_parking_observation.py::test_v2_projects_the_issued_question_guidance_or_reports_exact_location
  tests/runtime/test_graph_tools.py::test_b07_n05_empty_unknown_null_and_unverified_skip
  tests/runtime/test_object_matching.py::test_legacy_slot_still_runs_wp_a2_top_k_and_independent_mapping
  tests/runtime/test_object_matching.py::test_graph_score_failure_retains_all_asts_and_no_match_sets
  tests/runtime/test_graph_delivery.py::test_b06_x08_both_collection_and_each_judgment_branch_in_flight
)
printf 'RUN .venv/bin/pytest -q -v --basetemp %q' "$stage_output/pytest"
printf ' %q' "${cases[@]}"
printf '\n'
trap 'printf "FINAL EXIT %s\n" "$?"' EXIT
.venv/bin/pytest -q -v --basetemp "$stage_output/pytest" "${cases[@]}"
.venv/bin/python "$phase_dir/runtime_archive.py" "$stage_output/pytest" "$stage_output/runtime-archive.json"
