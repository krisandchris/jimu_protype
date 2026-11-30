#!/usr/bin/env bash
set -u
cd "$(dirname "$0")/../.." || exit 1
proof="$PWD/artifacts/fe4_r2_second"
export FE4_OUT="$proof/normal"
export FE4_R2_OUT="$proof/readonly"

run() {
    local log=$1
    shift
    printf '[%s] $ ' "$(date -Is)"
    printf '%q ' "$@"
    printf '\n'
    "$@" > "$proof/$log" 2>&1
    local status=$?
    printf '[%s] exit=%d\n' "$(date -Is)" "$status"
    return "$status"
}

run normal.log node artifacts/fe4_review/review.mjs &&
run readonly.log node artifacts/fe4_r2_second/readonly.mjs
