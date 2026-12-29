#!/usr/bin/env bash
# Prepares a release on a clean, up to date main that passed ci: writes the version, turns
# "Unreleased" of the changelog into it, commits and tags. It pushes nothing.
#
#   prepare_release.sh VERSION
set -euo pipefail
cd "$(dirname "$0")/../.."

stop() { echo "$1" >&2; exit 1; }
version=${1:-}
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+(-rc\.[0-9]+)?$ ]] || stop "Usage: make release VERSION=1.2.3, or 1.2.3-rc.1"
[[ $(git branch --show-current) == main ]] || stop "Releases start from main"
[[ -z $(git status --porcelain --untracked-files=no) ]] || stop "Commit or put away your changes first"
git fetch --quiet --tags origin main
[[ $(git rev-parse HEAD) == $(git rev-parse origin/main) ]] || stop "main and origin/main differ"
! git rev-parse --quiet --verify "refs/tags/v$version" > /dev/null || stop "v$version is already there"
passed=$(gh run list --workflow ci --commit "$(git rev-parse HEAD)" --status success --json databaseId --jq length)
[[ $passed != 0 ]] || stop "ci did not pass on this commit yet"

# A candidate changes no file: it is a tag alone.
if [[ $version != *-rc.* ]]; then
    VERSION=$version python3 - <<'PYTHON'
import datetime
import os
import re
from pathlib import Path

version = os.environ["VERSION"]
project = Path("backend/pyproject.toml")
project.write_text(
    re.sub(r'(?m)^version = ".*"$', f'version = "{version}"', project.read_text(), count=1)
)
changelog = Path(".github/CHANGELOG.md")
text = changelog.read_text()
if not re.search(rf"(?m)^## {re.escape(version)}(\s|$)", text):
    today = datetime.date.today().isoformat()
    text, found = re.subn(
        r"(?m)^## Unreleased$", f"## Unreleased\n\n## {version} ({today})", text, count=1
    )
    if not found:
        raise SystemExit("The changelog has no Unreleased part")
    changelog.write_text(text)
PYTHON
    .github/scripts/release_notes.sh "$version" > /dev/null || { git checkout --quiet -- backend/pyproject.toml .github/CHANGELOG.md; exit 1; }
    uv lock --quiet
    if [[ -n $(git status --porcelain --untracked-files=no) ]]; then
        git commit --quiet --message "chore: release $version" backend/pyproject.toml uv.lock .github/CHANGELOG.md
    fi
fi
.github/scripts/release_notes.sh "$version" > /dev/null
git tag "v$version"
echo "Ready. To release it: git push --atomic origin main v$version"
