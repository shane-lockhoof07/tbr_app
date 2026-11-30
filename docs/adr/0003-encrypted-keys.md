# 0003: API keys in the database, encrypted

**Status:** accepted, 2026-11

## Context
Model provider keys and each person's Immich key used to be environment variables, so
changing one meant editing a cluster secret and restarting the pod. With several people, each
with their own Immich, that doesn't scale, and admins should be able to rotate a provider key
from the UI.

## Decision
Keys entered in the app are stored encrypted with AES-256-GCM. The master key comes from
`TBR_MASTER_KEYS` (the cluster secret), never from the database. Each ciphertext:
- is bound to its row and field through the associated data, so it can't be copied into
  another row;
- carries its key version, so a new master key can be added and everything re-encrypted
  (`python -m app.cli reencrypt`) without downtime.

Keys are write-only in the UI (only the last four characters come back), masked in logs, and
can't be saved at all until a master key is configured.

## Consequences
- Rotation is a UI action, and the audit log records it.
- A database copy alone reveals no keys; the master key alone reveals nothing.
- Losing the master key means re-entering keys, not losing data.
