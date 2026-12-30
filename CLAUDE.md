# CLAUDE.md

A self-hosted "to be read" list for a household: screenshots of book recommendations in an
Immich album become books on a shelf, read by a fast vision model at once and re-read overnight
by a stronger one. Runs on a Raspberry Pi; the repo is public. Read `docs/adr/` before changing
how parts fit together, `docs/auth-and-roles.md` before touching access, and
`docs/ai-routing.md` before touching anything that calls a model.

## Layout

- `api/`: Python, FastAPI, async SQLAlchemy on SQLite. The Immich poller and the job queue run
  inside it. In `api/app/`:
  - `routes/` (one file per area), `models/`, `schemas.py`, `auth/` (`access.py` decides who
    sees which book).
  - `services/library/`: free e-books and audiobooks (`docs/library.md`), with its own download worker.
  - `services/`: `ingest.py` (screenshot to books), `refine.py` (the overnight pass), `jobs.py`,
    `metadata.py` (Open Library), `ai/` (router, providers, prices).
  - `demo.py`: the public demo's made-up data. `alembic/versions/` holds the migrations.
- `app/`: Vue 3, Pinia and Tailwind, built with Vite, served by nginx with a strict CSP
  (`security-headers.conf`). An installable PWA. `ios/` is a Capacitor shell.
  `src/views/` pages, `src/components/`, `src/stores/`, `src/services/api.js` (every API call).
- `deploy/`: Kubernetes manifests (kustomize).

## Rules that are easy to break

- **A person has the last word.** A book someone confirmed or edited is locked (`locked_at`):
  automated passes never change it, they attach a `suggestion`. The overnight pass never deletes
  a book, it flags it.
- **`auth/access.py` is the only place that decides who sees or changes a book.** Routes don't
  filter by owner themselves. A book you can't see is a 404, not a 403. Admins get no access to
  other people's libraries.
- **Every route needs a policy** in `POLICY` in `tests/test_access_matrix.py`; a route without
  one fails the tests. Don't hide a route from the OpenAPI schema: the test finds routes there.
- **A new route that changes accounts or settings, or reaches outside,** usually also belongs in
  `BLOCKED` in `demo.py`, or a demo visitor can use it.
- **No database transaction stays open across a network call.** Do the download, model and
  catalogue calls first, then one short write.
- **One process, by design** (ADR 0001): rate limits, the poller and the job worker live in
  memory. Don't add a second worker or replica.
- **Model calls go through `services/ai/router.py`** and name a route and tier, never a model.
  If you change what `extract.py` asks the model, change its `PROMPT_VERSION`.
- **A schema change needs both the model and an Alembic migration** (batch mode); a test compares
  the two. **Migrations must let the previous release run:** a failed update goes back one
  version on the new database (`.github/older-version.sh`), so add columns and tables, never
  rename or drop one the last release uses.
- **Keys are write-only:** encrypted in the database, never returned beyond the last four
  characters, never logged. Tests reuse the fake keys already there.
- **No third-party scripts, fonts or calls from the browser** (CSP). Only book covers come from
  outside, and their hosts must be in both `img-src` and `connect-src`.
- **The app is used on phones.** Check that a page still works at 360px wide.
- **Server checks must accept everything the app itself produces.** Errors say what was wrong.
- No new dependencies unless the task needs one; Python dependencies are hash-locked
  (`requirements.lock`), so say why in the PR.

## Checks (the same as CI)

- `api/`: Python 3.12 on Linux. `pip install --require-hashes -r requirements.lock`,
  `pip install pytest pytest-asyncio`, `pytest -q`. No network, keys or database server needed.
- `app/`: `npm ci`, `npm run build`, and `npm test` if `package.json` has it. The tests are plain
  Node (`node --test src/utils/__tests__/*.test.mjs`): put logic worth testing in `src/utils/`.
  Nothing tests how it looks: say what you checked by hand and what you could not (a phone). A PR
  that changes `app/` gets before/after screenshots of the demo in a comment
  (`.github/screenshots/`); a new view needs adding to `pages.json` there.

## Style

- Comments say why, in plain sentences. Small, focused changes: don't reformat or rename code
  the task doesn't touch.
- Use made-up people and libraries in tests, never the household's. Real book titles are fine.
- PR descriptions: what changed, why, how it was tested, and anything you guessed.
