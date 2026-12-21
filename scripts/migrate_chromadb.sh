#!/usr/bin/env bash
# Run once on the Linux Docker host, before recreating the legacy backend.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
id=$(docker compose ps -q backend)
if [[ -z "$id" ]]; then
    echo "Start the existing backend with docker compose start backend first." >&2
    exit 1
fi
volume=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/app/data"}}{{.Name}}{{end}}{{end}}' "$id")
[[ -n "$volume" ]] || { echo "Missing /app/data named volume" >&2; exit 1; }
image=$(docker inspect -f '{{.Image}}' "$id")
docker exec "$id" sh -ec '
    if [ -L /app/chromadb ] || [ -e /app/data/chromadb ] || [ -L /app/data/chromadb ]; then
        echo "Already linked or destination exists. Inspect before proceeding." >&2
        exit 1
    fi
'
source_state=$(docker exec "$id" sh -ec '
    if [ -d /app/chromadb ]; then echo found
    elif [ ! -e /app/chromadb ]; then echo absent
    else exit 1; fi
')
if [[ "$source_state" == absent ]]; then
    echo "No /app/chromadb directory. No index to migrate."
    exit 0
fi

backup=$(mktemp -d "${HOME}/heranchat-chroma.XXXXXXXX")
echo "Backup directory: $backup"
echo "Target volume: $volume"
docker stop -t 60 "$id"
echo "Backend stopped. Keep the old container until migration succeeds."
docker cp "$id:/app/chromadb" - > "$backup/chromadb.tar"
(cd "$backup" && tar -tf chromadb.tar >/dev/null && sha256sum chromadb.tar > SHA256SUMS)

# Use the original image offline. Extract and compare before publishing the directory.
docker run --rm -i --network none -v "$volume:/app/data" --entrypoint sh "$image" -ec '
    cd /app/data
    stage=$(mktemp -d .chroma.XXXXXXXX)
    tar -xf - -C "$stage"
    test -d "$stage/chromadb"
    test ! -L "$stage/chromadb"
    echo "$stage"
' < "$backup/chromadb.tar" > "$backup/stage"
stage=$(cat "$backup/stage")
[[ "$stage" =~ ^\.chroma\.[[:alnum:]]{8}$ ]]
docker run --rm -i --network none -v "$volume:/app/data" --entrypoint sh "$image" -ec '
    cd /app/data
    tar -C "$1" --compare -f -
    mv -nT "$1/chromadb" chromadb
    rmdir "$1"
' sh "$stage" < "$backup/chromadb.tar"
echo "Verified /app/data/chromadb. Deploy the new backend now."
