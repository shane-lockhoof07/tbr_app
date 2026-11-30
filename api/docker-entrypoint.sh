#!/bin/sh
# Migrate, then serve. Safe here because the API runs as exactly one replica:
# nothing else can be migrating the same SQLite file at the same time.
set -e
alembic upgrade head
exec "$@"
