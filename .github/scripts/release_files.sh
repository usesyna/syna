#!/usr/bin/env bash
# Writes the two files people install Syna from, attached to every release:
# docker-compose.yml, the production stack reading .env, and example.env, its
# configuration with the version of the release. The two required secrets are left
# out of example.env: the installation guide appends generated ones.
#
#   release_files.sh VERSION FOLDER
set -euo pipefail

if [[ $# != 2 || ! $1 =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; then
    echo "Usage: $0 VERSION FOLDER, for example $0 1.2.3 out" >&2
    exit 2
fi
version=$1
folder=$2
root=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$folder"

{
    echo "# Syna $version. Configuration: the file .env next to this one."
    echo "# Guide: https://usesyna.com/docs/operate/install/"
    sed -n '/^name:/,$p' "$root/docker-compose.prod.yml" |
        sed 's/SYNA_ENV_FILE:-\.env\.production/SYNA_ENV_FILE:-.env/'
} > "$folder/docker-compose.yml"

{
    echo "# Configuration of Syna $version, read by docker-compose.yml. Save it as .env."
    echo "# Every setting: https://usesyna.com/docs/reference/configuration/"
    echo
    sed -n '/^# --- Required ---/,$p' "$root/.env.production.example" |
        sed -e 's/`make setup-token`/`docker compose exec api syna admin setup-token`/' \
            -e 's/`make up BUILD=1` builds/`make up BUILD=1`, in a clone, builds/' \
            -e 's/^SYNA_SECRET_KEY=$/# SYNA_SECRET_KEY=/' \
            -e 's/^POSTGRES_PASSWORD=$/# POSTGRES_PASSWORD=/' \
            -e "s/^SYNA_VERSION=.*/SYNA_VERSION=$version/"
} > "$folder/example.env"

# A change to the sources that these rules no longer match must not reach a release.
grep -q '^name:' "$folder/docker-compose.yml"
grep -qF 'SYNA_ENV_FILE:-.env}' "$folder/docker-compose.yml"
grep -qxF "SYNA_VERSION=$version" "$folder/example.env"
[[ $(grep -cE '^# (SYNA_SECRET_KEY|POSTGRES_PASSWORD)=$' "$folder/example.env") == 2 ]]
