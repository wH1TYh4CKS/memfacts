#!/bin/sh
# Demo with a made-up session: no GPU, no model, no real history. Everything lives in a temp folder.
set -e
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export MEMFACTS_TRANSCRIPTS="$tmp/projects" MEMFACTS_DB="$tmp/memfacts.db" MEMFACTS_SRC="$tmp/none.db"
run() { echo "\$ memfacts.py $*"; python3 "$here/memfacts.py" "$@" && { echo; return 0; }; code=$?; echo; return $code; }

python3 "$here/demo/make_session.py" "$tmp/projects"
run sync
run recent 3
run find pytest
run check
python3 "$here/demo/make_session.py" "$tmp/projects" --tamper
echo "(the source session file was just changed behind the store's back)"
if run check; then echo "unexpected: check passed"; exit 1; fi
echo "check exited with a non-zero code, as intended"
