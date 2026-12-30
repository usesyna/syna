#!/usr/bin/env bash
# On main: says tested=true when the pull request just merged was checked with exactly the
# files main has now, so that the same tests need not run twice. Any doubt runs them:
# a commit that did not come from a pull request of this repository, a branch that was
# behind main, a commit before it whose own checks did not pass.
#
#   already_tested.sh LAST_SUCCESSFUL_SHA
set -euo pipefail

again() {
    echo "The tests run: $1."
    exit 0
}

base=${1:-}
[[ -n "$base" && "$(git rev-parse HEAD^)" == "$base" ]] ||
    again "the checks of the commit before this one did not pass, or were stopped"

head=$(gh api "repos/$GITHUB_REPOSITORY/commits/$GITHUB_SHA/pulls" --jq "
    [.[] | select(.merge_commit_sha == \"$GITHUB_SHA\" and .base.ref == \"main\"
        and .head.repo.full_name == \"$GITHUB_REPOSITORY\")][0].head.sha // \"\"") ||
    again "could not look up the pull request"
[[ "$head" =~ ^[0-9a-f]{40}$ ]] || again "no pull request of this repository brought this commit"

tree=$(gh api "repos/$GITHUB_REPOSITORY/git/commits/$head" --jq .tree.sha) ||
    again "could not look up the files of the pull request"
[[ "$tree" == "$(git rev-parse 'HEAD^{tree}')" ]] || again "main had changed since the pull request"

passed=$(gh api \
    "repos/$GITHUB_REPOSITORY/actions/workflows/ci.yml/runs?event=pull_request&head_sha=$head&status=success&per_page=1" \
    --jq .total_count) || again "could not look up the checks of the pull request"
[[ "$passed" =~ ^[1-9][0-9]*$ ]] || again "the checks of the pull request did not pass"

echo "The same files passed the checks of the pull request, at $head."
echo "tested=true" >> "$GITHUB_OUTPUT"
