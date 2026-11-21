#!/usr/bin/env bash
set -euo pipefail

if ! base=$(gh api \
    "repos/$GITHUB_REPOSITORY/actions/workflows/ci.yml/runs?branch=main&event=push&status=success&per_page=1" \
    --jq '.workflow_runs[0].head_sha'); then
    echo "::warning::Could not look up the last successful main CI run. Running the full matrix."
    exit 0
fi

if [[ "$base" =~ ^[0-9a-f]{40}$ ]] && git merge-base --is-ancestor "$base" HEAD; then
    printf 'sha=%s\n' "$base" >> "$GITHUB_OUTPUT"
fi
