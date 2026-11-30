# 0001: SQLite, one replica

**Status:** accepted, 2026-11

## Context
The app started on a shared Postgres 14 that also served other apps on the same Pi. Running
it that way meant one more database to back up, upgrade and hand out credentials for, and
it tied this app's uptime to that server. The data is small: hundreds of books per person,
a few writes a minute at most.

## Decision
SQLite in WAL mode, as a single file on the API's own volume.
- **One API replica, `Recreate` deploys:** two processes never open the file across a
  rollout.
- **Writes use `BEGIN IMMEDIATE`, and no transaction is held across a network call:** model
  calls and downloads happen first, then a short write.
- **Alembic migrations in batch mode, applied on start.** A test checks that the migrations
  and the models produce the same schema.
- **Backups:** `sqlite3.backup()` while running. A copied file can catch it mid-write.

## Consequences
- No database server, credentials or network hop. Backup and restore is one file.
- No horizontal scaling. That's acceptable for a household app, and the reason for choosing
  this. If it ever changes, SQLAlchemy keeps the move to Postgres mechanical.
- In-process state (rate limits, the job worker, the Immich poller) is safe because there is
  exactly one process.
