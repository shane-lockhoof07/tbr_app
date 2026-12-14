#!/usr/bin/env bash
#
# The previous release must run on a database that this one has changed: that
# is how a failed update goes back.
#
#   older-version.sh NAME=OLD_IMAGE... -- NAME=NEW_IMAGE...
#
# The old version makes a database with the demo's books, the new one takes it
# over, then the old one has to start on it again, sign someone in, open the
# pages' data and save a change. Only the API touches the database.
set -euo pipefail

old="" new="" side=old
for arg in "$@"; do
    case "$arg" in
        --) side=new ;;
        tbr-api=*) printf -v "$side" %s "${arg#*=}" ;;
    esac
done
[[ -n "$old" && -n "$new" ]] || { echo "usage: older-version.sh tbr-api=OLD -- tbr-api=NEW" >&2; exit 1; }
id="tbr-older-version-$$"
port="${PORT:-18099}"
url="http://127.0.0.1:$port/api"
jar="$(mktemp)"
trap 'docker rm -f "$id" >/dev/null 2>&1; docker volume rm "$id" >/dev/null 2>&1; rm -f "$jar"' EXIT
docker volume create "$id" >/dev/null

fail() { echo "::error::$1" >&2; docker logs "$id" >&2; return 1; }

call() { curl -fsS -b "$jar" -H "X-Requested-With: tbr" -H "Content-Type: application/json" "$@"; }

# try IMAGE DEMO: run it on the database and use it. Demo mode makes the sample
# data afresh, so only the first run has it on.
try() {
    local book path note="Check $RANDOM"
    docker rm -f "$id" >/dev/null 2>&1 || true
    docker run -d --name "$id" -p "127.0.0.1:$port:8000" -v "$id:/data" \
        -e TBR_DEMO="$2" -e COOKIE_SECURE=false -e INGEST_ENABLED=false "$1" >/dev/null
    curl -fsS --retry 40 --retry-delay 1 --retry-all-errors "$url/health" >/dev/null 2>&1 ||
        { fail "$1 doesn't start on this database"; return 1; }
    call -o /dev/null -c "$jar" -d '{"username":"admin","password":"demo-admin-pass"}' "$url/auth/login" ||
        { fail "$1 can't sign in with this database"; return 1; }
    for path in admin/users admin/audit admin/ai/providers admin/ai/routes admin/ai/usage admin/jobs; do
        call -o /dev/null "$url/$path" || { fail "$1 fails on $path with this database"; return 1; }
    done
    call -o /dev/null -c "$jar" -d '{"username":"reader","password":"demo-reader-pass"}' "$url/auth/login" &&
        book="$(call "$url/books" | jq -er '[.. | .id? // empty][0]')" ||
        { fail "$1 can't list the books in this database"; return 1; }
    for path in "books/$book" "books?group_by_series=true" shares me/ai-usage me/immich immich/status; do
        call -o /dev/null "$url/$path" || { fail "$1 fails on $path with this database"; return 1; }
    done
    call -o /dev/null -X PATCH -d "{\"title\":\"$note\"}" "$url/books/$book" &&
        [[ "$(call "$url/books/$book")" == *"$note"* ]] ||
        { fail "$1 can't save with this database"; return 1; }
    echo "ok: $1"
}
try "$old" true
try "$new" false
try "$old" false
