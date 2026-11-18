#!/usr/bin/env bash
# Runs the test files of one CI job as PARTS processes side by side, then prints the
# output of each. The job's files are split into JOBS x PARTS shards by
# test_shards.py; every process gets a database of its own (the suites run one
# process per database) and, for the end-to-end suite, its own stack and ports:
# SYNA_TEST_DATABASE, SYNA_E2E_DATABASE and the SYNA_E2E_*_PORT variables, when set,
# are the base the process number is added to.
#
#   run_shard.sh backend|e2e JOBS JOB PARTS
#
# Reports and logs go to $RUNNER_TEMP: <suite>-<part>.log, junit-<part>.xml (backend),
# e2e-<part>.json (end-to-end).
set -euo pipefail

suite=$1
jobs=$2
job=$3
parts=$4
root=$(cd "$(dirname "$0")/../.." && pwd)
out=${RUNNER_TEMP:-/tmp}

run() {
    local part=$1
    shift
    case "$suite" in
        backend)
            cd "$root/backend"
            SYNA_TEST_DATABASE="${SYNA_TEST_DATABASE:-syna_test}_$part" SYNA_STORAGE_DIR="$out/storage-$part" \
                exec uv run pytest -q -rs -p no:cacheprovider --junitxml="$out/junit-$part.xml" "$@"
            ;;
        e2e)
            cd "$root/frontend"
            SYNA_E2E_API_PORT=$((${SYNA_E2E_API_PORT:-8020} + part - 1)) \
                SYNA_E2E_WEB_PORT=$((${SYNA_E2E_WEB_PORT:-5190} + part - 1)) \
                SYNA_E2E_DATABASE="${SYNA_E2E_DATABASE:-syna_e2e}_$part" \
                PLAYWRIGHT_JSON_OUTPUT_NAME="$out/e2e-$part.json" \
                exec pnpm exec playwright test --output "test-results/$part" "$@"
            ;;
        *)
            echo "unknown suite: $suite" >&2
            exit 2
            ;;
    esac
}

pids=()
for part in $(seq "$parts"); do
    files=()
    while IFS= read -r file; do
        [ -n "$file" ] && files+=("$file")
    done < <(python3 "$root/.github/scripts/test_shards.py" split "$suite" $((jobs * parts)) $(((job - 1) * parts + part)))
    log="$out/$suite-$part.log"
    if [ ${#files[@]} -eq 0 ]; then
        echo "No test files for this process" >"$log"
        pids+=("")
        continue
    fi
    if [ "$parts" = 1 ]; then
        # A single process prints as it goes.
        (run "$part" "${files[@]}") 2>&1 | tee "$log"
        exit "${PIPESTATUS[0]}"
    fi
    (run "$part" "${files[@]}") >"$log" 2>&1 &
    pids+=("$!")
done

status=0
for part in $(seq "$parts"); do
    pid=${pids[part - 1]}
    log="$out/$suite-$part.log"
    if [ -z "$pid" ] || wait "$pid"; then
        echo "::group::Process $part passed"
        cat "$log"
        echo "::endgroup::"
    else
        status=1
        echo "::error::Process $part of this job failed: its output follows"
        cat "$log"
    fi
done
exit "$status"
