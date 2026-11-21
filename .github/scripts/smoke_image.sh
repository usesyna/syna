#!/usr/bin/env bash
# Starts an image as docker-compose.prod.yml does and checks that it answers.
#
#   smoke_image.sh backend IMAGE
#       applies the migrations, then waits until the API reports healthy
#   smoke_image.sh web IMAGE [BACKEND_IMAGE]
#       serves the app; with BACKEND_IMAGE the API runs behind it and /api must answer,
#       without it /api must reach the proxy (502: no API behind it)
#
# The database is a throwaway pgvector container, or SMOKE_DATABASE_URL when set
# (a postgresql+psycopg:// URL reachable from containers), with SMOKE_SECRET_KEY when
# that database was already set up by an earlier run.
set -euo pipefail

kind=$1
image=$2
backend=${3:-}
name=syna-smoke-$$

cleanup() {
    docker rm -f "$name-db" "$name-api" "$name-web" >/dev/null 2>&1 || true
    docker network rm "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT
docker network create "$name" >/dev/null

fail() {
    echo "smoke test failed: $1" >&2
    exit 1
}

# The container's own HEALTHCHECK, for at most $2 seconds.
wait_healthy() {
    local status
    for _ in $(seq "$2"); do
        status=$(docker inspect -f '{{.State.Status}} {{.State.Health.Status}}' "$1")
        case "$status" in
            "running healthy") return 0 ;;
            running*) sleep 1 ;;
            *) break ;;
        esac
    done
    docker logs "$1" >&2 || true
    fail "$1 is not healthy ($status)"
}

start_api() {
    local database=${SMOKE_DATABASE_URL:-}
    if [ -z "$database" ]; then
        docker run -d --name "$name-db" --network "$name" -e POSTGRES_USER=syna \
            -e POSTGRES_PASSWORD=syna -e POSTGRES_DB=syna pgvector/pgvector:pg17 >/dev/null
        # Over TCP: during its first start the server listens on its socket only.
        for _ in $(seq 60); do
            docker exec "$name-db" pg_isready -q -h 127.0.0.1 -U syna -d syna && break
            sleep 1
        done
        database="postgresql+psycopg://syna:syna@$name-db:5432/syna"
    fi
    local key=${SMOKE_SECRET_KEY:-$(openssl rand -hex 32)}
    local env=(-e "SYNA_DATABASE_URL=$database" -e "SYNA_SECRET_KEY=$key")
    local revision
    docker run --rm --network "$name" "${env[@]}" "$1" alembic upgrade head
    if ! revision=$(docker run --rm --network "$name" "${env[@]}" "$1" alembic current) ||
        ! grep -q '(head)' <<< "$revision"; then
        fail "the database is not at the latest migration"
    fi
    docker run -d --name "$name-api" --network "$name" --network-alias api "${env[@]}" "$1" >/dev/null
    wait_healthy "$name-api" 90
    docker exec "$name-api" sh -c 'pg_dump --version && pg_restore --version && git --version'
}

# GET inside the web container, which serves on port 80.
get() {
    docker exec "$name-web" wget -q -O - "http://127.0.0.1$1"
}

case "$kind" in
    backend)
        start_api "$image"
        ;;
    web)
        [ -z "$backend" ] || start_api "$backend"
        docker run -d --name "$name-web" --network "$name" "$image" >/dev/null
        wait_healthy "$name-web" 30
        [ "$(docker exec "$name-web" id -u)" != 0 ] || fail "the web server runs as root"
        # Read the whole response before matching so an early match cannot break wget's pipe.
        if ! html=$(get /) || ! grep -q '<div id="root">' <<< "$html"; then
            fail "/ is not the app"
        fi
        if ! route=$(get /some/page/of/the/app) || ! grep -q '<div id="root">' <<< "$route"; then
            fail "app routes do not fall back to the app"
        fi
        scripts=$(grep -o -m 1 '/assets/[^"]*\.js' <<< "$html" || true)
        script=${scripts%%$'\n'*}
        if [ -z "$script" ] || ! get "$script" >/dev/null; then
            fail "the app's script is not served"
        fi
        if [ -n "$backend" ]; then
            if ! health=$(get /api/v1/health) || ! grep -q '"ok"' <<< "$health"; then
                fail "/api/v1/health does not reach the API"
            fi
        else
            answer=$(docker exec "$name-web" wget -q -O /dev/null http://127.0.0.1/api/v1/health 2>&1 || true)
            grep -q 502 <<<"$answer" || fail "/api is not proxied ($answer)"
        fi
        ;;
    *)
        fail "unknown image kind: $kind"
        ;;
esac
echo "smoke test passed: $kind $image"
