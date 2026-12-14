#!/bin/sh
#   (a command)     migrate, then run it. Safe here because the API runs as
#                   exactly one replica: nothing else can be migrating the same
#                   SQLite file at the same time.
#   snapshot DIR    copy the database to DIR while the app runs; never migrates
#   version         print the version
set -e
case "$1" in
    version) echo "$APP_VERSION"; exit ;;
    snapshot) shift; exec python -m scripts.snapshot "$@" ;;
esac
python -m app.migrate
exec "$@"
