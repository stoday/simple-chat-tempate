#!/usr/bin/env bash
# Offline test: run the migration's real tar and verification commands against fixtures.
set -euo pipefail
cd "$(dirname "$0")/.."
export HOME
HOME=$(mktemp -d "$PWD/.test-chroma.XXXXXXXX")
[[ "$(realpath "$HOME")" == "$(pwd -P)"/.test-chroma.???????? ]]
trap 'rm -rf -- "$HOME"' EXIT
mkdir -p "$HOME/app/data"

docker() {
    case "$1" in
        compose|inspect) echo fixture ;;
        exec) sh -ec "${5//\/app\//$HOME/app/}" ;;
        stop) touch "$HOME/stopped" ;;
        cp)
            test -e "$HOME/stopped" || return 1
            tar -C "$HOME/app" -cf - chromadb ;;
        run)
            while [[ $# -gt 0 && "$1" != -ec ]]; do shift; done
            local script=$2
            shift 2
            if [[ "$script" == *--compare* && "${CORRUPT:-}" == yes ]]; then
                echo changed > "$HOME/app/data/$2/chromadb/index/chroma.sqlite3"
            fi
            sh -ec "${script//\/app\//$HOME/app/}" "$@" ;;
        *) return 1 ;;
    esac
}
export -f docker

bash scripts/migrate_chromadb.sh
test ! -e "$HOME/stopped"
mkdir -p "$HOME/app/chromadb/index"
printf 'fixture' > "$HOME/app/chromadb/index/chroma.sqlite3"
if CORRUPT=yes bash scripts/migrate_chromadb.sh; then exit 1; fi
test ! -e "$HOME/app/data/chromadb"
bash scripts/migrate_chromadb.sh
cmp "$HOME/app/chromadb/index/chroma.sqlite3" "$HOME/app/data/chromadb/index/chroma.sqlite3"
if bash scripts/migrate_chromadb.sh; then exit 1; fi
echo "Migration checks passed"
