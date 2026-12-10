#!/bin/sh
# Checks the configuration every production container needs, then runs the command.
set -eu

fail() {
    echo "error: $1" >&2
    exit 1
}

case "${SYNA_SECRET_KEY:-}" in
    "") fail "SYNA_SECRET_KEY is empty. Generate one with: openssl rand -hex 32" ;;
    change-me-in-production)
        fail "SYNA_SECRET_KEY is the development key. Generate one with: openssl rand -hex 32" ;;
    *"<"*">"*)
        fail "SYNA_SECRET_KEY is still a placeholder such as <...>. Generate one with: openssl rand -hex 32" ;;
esac

# The address users open: https on the configured domain, otherwise the local port.
if [ -z "${SYNA_PUBLIC_BASE_URL:-}" ]; then
    if [ -n "${SYNA_DOMAIN:-}" ]; then
        SYNA_PUBLIC_BASE_URL="https://${SYNA_DOMAIN}"
    elif [ "${SYNA_HTTP_PORT:-80}" = "80" ]; then
        SYNA_PUBLIC_BASE_URL="http://localhost"
    else
        SYNA_PUBLIC_BASE_URL="http://localhost:${SYNA_HTTP_PORT}"
    fi
    export SYNA_PUBLIC_BASE_URL
fi

exec "$@"
