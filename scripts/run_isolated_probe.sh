#!/usr/bin/env bash
# Run a one-off Python probe with the deployed parser and no service credentials.
set -euo pipefail

if [[ ! ${1:-} =~ ^[1-9][0-9]*$ ]]; then
    echo "Expected run_isolated_probe.sh TIMEOUT_SECONDS [python arguments...]" >&2
    exit 2
fi
seconds=$1
shift

cd "$(dirname "$0")/.."
image=$(docker compose -f compose.yaml -f compose.compute.yaml \
    --project-name reaction-database-compute images -q upload-worker)
if [[ ! $image =~ ^(sha256:)?[[:xdigit:]]{64}$ ]]; then
    echo "Could not identify a single deployed upload-worker image" >&2
    exit 1
fi

# Keep the deadline inside the container so it survives a disconnected client.
exec docker run --rm --init -i --pull=never --network none --read-only \
    --tmpfs /tmp:rw,nosuid,nodev,mode=1777 --cpus 1 \
    --env OMP_NUM_THREADS=1 --env OPENBLAS_NUM_THREADS=1 --env MKL_NUM_THREADS=1 \
    --entrypoint /usr/bin/timeout "$image" --kill-after=5s "${seconds}s" python -B "$@"
