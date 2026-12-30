#!/usr/bin/env bash
# Starts a throwaway PostgreSQL for the tests on port 5432, as the container syna-test-db:
# its files stay in memory and nothing is made durable, which the tests never need. The
# processes of a job share it, each with its own database, hence the room for locks.
set -euo pipefail

docker run --detach --name syna-test-db --publish 5432:5432 \
    --tmpfs /var/lib/postgresql/data --shm-size 1g \
    --env POSTGRES_USER=syna --env POSTGRES_PASSWORD=syna --env POSTGRES_DB=syna \
    pgvector/pgvector:pg17 postgres \
    -c fsync=off -c synchronous_commit=off -c full_page_writes=off \
    -c wal_level=minimal -c max_wal_senders=0 -c max_wal_size=512MB \
    -c shared_buffers=512MB -c max_locks_per_transaction=256 -c track_commit_timestamp=on \
    >/dev/null

# Over TCP: the server that prepares the data folder listens on the socket only.
for _ in {1..120}; do
    if docker exec syna-test-db pg_isready -q -h 127.0.0.1 -U syna -d syna; then
        exit 0
    fi
    sleep 0.5
done
docker logs syna-test-db
exit 1
