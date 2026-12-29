#!/usr/bin/env bash
# Prints what .github/CHANGELOG.md says of a version, the opening of the notes of its
# release. A candidate reads the release it leads to, or "Unreleased" while that has no part
# of its own. Fails when there is nothing to say.
#
#   release_notes.sh VERSION
set -euo pipefail

if [[ $# != 1 ]]; then
    echo "Usage: $0 VERSION, for example $0 1.2.3" >&2
    exit 2
fi
changelog=$(dirname "$0")/../CHANGELOG.md
section() { awk -v name="$1" '/^## / { found = ($2 == name); next } found { print }' "$changelog"; }
notes=$(section "${1%%-*}")
if [[ $1 == *-* && -z "${notes//[[:space:]]/}" ]]; then notes=$(section Unreleased); fi
if [[ -z "${notes//[[:space:]]/}" ]]; then
    echo "The changelog says nothing of $1" >&2
    exit 1
fi
echo "$notes"
