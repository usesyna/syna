#!/usr/bin/env bash
# Runs the test files of one job as PARTS processes side by side, then prints the
# output of each. The job's files are split into JOBS x PARTS shards by
# test_shards.py; every process gets a database of its own (the suites run one
# process per database) and, for the end-to-end suite, its own stack and ports:
# SYNA_TEST_DATABASE, SYNA_E2E_DATABASE and the SYNA_E2E_*_PORT variables, when set,
# are the base the process number is added to.
#
#   run_shard.sh backend|e2e JOBS JOB PARTS
#
# Sync the workspace before running this script. Reports and logs go to $RUNNER_TEMP
# in CI or a fresh temporary directory locally.
set -euo pipefail

if [[ $# != 4 || ! $1 =~ ^(backend|e2e)$ || ! $2 =~ ^[1-9][0-9]*$ ||
    ! $3 =~ ^[1-9][0-9]*$ || ! $4 =~ ^[1-9][0-9]*$ || $3 -gt $2 ]]; then
    echo "Usage: $0 backend|e2e JOBS JOB PARTS (1 <= JOB <= JOBS, PARTS >= 1)" >&2
    exit 2
fi

suite=$1
jobs=$2
job=$3
parts=$4
root=$(cd "$(dirname "$0")/../.." && pwd)
out=${RUNNER_TEMP:-}
if [[ -z "$out" ]]; then
    out=$(mktemp -d "${TMPDIR:-/tmp}/syna-tests.XXXXXX")
    echo "Test reports and logs: $out"
fi

run() {
    local part=$1
    shift
    case "$suite" in
        backend)
            cd "$root/backend"
            SYNA_TEST_DATABASE="${SYNA_TEST_DATABASE:-syna_test}_$part" SYNA_STORAGE_DIR="$out/storage-$part" \
                exec uv run --no-sync pytest -q -rs -p no:cacheprovider --junitxml="$out/junit-$part.xml" "$@"
            ;;
        e2e)
            cd "$root/frontend"
            SYNA_E2E_API_PORT=$((${SYNA_E2E_API_PORT:-8020} + part - 1)) \
                SYNA_E2E_WEB_PORT=$((${SYNA_E2E_WEB_PORT:-5190} + part - 1)) \
                SYNA_E2E_DATABASE="${SYNA_E2E_DATABASE:-syna_e2e}_$part" \
                PLAYWRIGHT_JSON_OUTPUT_NAME="$out/e2e-$part.json" \
                exec pnpm exec playwright test --output "test-results/$part" "$@"
            ;;
    esac
}

# Plan every process before launching tests, so a failed split fails the whole job.
assignments=()
for ((part = 1; part <= parts; part++)); do
    files=$(python3 "$root/.github/scripts/test_shards.py" split "$suite" \
        $((jobs * parts)) $(((job - 1) * parts + part)))
    assignments+=("$files")
done

pids=()
for ((part = 1; part <= parts; part++)); do
    log="$out/$suite-$part.log"
    assignment=${assignments[part - 1]}
    if [[ -z "$assignment" ]]; then
        echo "No test files for this process" >"$log"
        pids+=("")
        continue
    fi
    files=()
    while IFS= read -r file; do
        files+=("$file")
    done <<< "$assignment"
    if [ "$parts" = 1 ]; then
        # A single process prints as it goes.
        (run "$part" "${files[@]}") 2>&1 | tee "$log"
        exit 0
    fi
    (run "$part" "${files[@]}") >"$log" 2>&1 &
    pids+=("$!")
done

status=0
for ((part = 1; part <= parts; part++)); do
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
