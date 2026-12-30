# TBR

A self-hosted "to be read" list that fills itself. Screenshot a book recommendation on your
phone, drop it in a photo album or upload it, and the books in it appear on your shelf: read by a fast
vision model right away, then re-read overnight by a stronger one that corrects the first
pass.

Built to run on a Raspberry Pi 5 under k3s, for a household: several people, each with their
own library, who can share read-only with each other.

![The shelf](docs/images/shelf.png)

## What it does

- **Shelves:** To Be Read and My Library, arranged by genre or series, with search, sorting,
  ratings and read/listened tracking. Covers and metadata come from Open Library.
- **Reading now and Up next:** the top shelf holds the books you are reading and the ones you
  plan to read after them, in your order.
- **Free e-books and audiobooks (optional):** finds your books on
  [Project Gutenberg](https://www.gutenberg.org) and [LibriVox](https://librivox.org), lets you
  read or hear a sample, and downloads them for [Kavita](https://www.kavitareader.com) and
  [Audiobookshelf](https://www.audiobookshelf.org). Reading there moves the book on your shelf;
  when you finish, keep the download or remove it. See [docs/library.md](docs/library.md).
- **Reading wrapped:** each year in books: how many, month by month, top genres, read or
  listened, and your highest rated.
- **Screenshots become books:** the app watches an album in your [Immich](https://immich.app)
  photo library. Each new screenshot goes to a vision model, which lists the books in it.
- **Or add a photo directly:** take or choose a photo of a cover, a shelf or a list under
  **Add Book**. It works the same way, without Immich. Once a photo is sent you can put the
  phone away and follow it from any device.
- **Fast now, better overnight:** a fast model adds books immediately. Overnight, a strong
  model re-reads the same screenshot and reconciles the two readings. It fixes misreads,
  adds books the fast pass missed, and flags ones it invented. It never edits a book you've
  already checked; it leaves a suggestion instead.
- **Review with the evidence:** every automatic book shows the screenshot it came from and
  both readings. Your confirmations and corrections are saved as labelled training data.
- **Several people:** admin, member and viewer roles; per-user libraries and Immich
  connections; read-only library sharing; per-user monthly AI spend limits.
- **Any model provider, set in the UI:** Anthropic, local models on the home GPU through
  model-hub's queue, or anything with an OpenAI-compatible API (OpenAI, OpenRouter, a local
  Ollama). Each AI task picks its fast and strong models, the
  refusal fallback and the overnight window.

![Reviewing an automatic book](docs/images/review.png)

Screenshots are from the built-in demo. Book covers load from [Open Library](https://openlibrary.org)
and belong to their publishers.

## Architecture

```mermaid
flowchart LR
    phone[Phone] -->|screenshot| immich[(Immich)]
    phone -->|photo upload| web
    browser[Browser / iOS shell] --> ingress[Ingress] --> web[nginx + Vue SPA]
    web -->|/tbr/api| api[FastAPI]
    api -->|poll album| immich
    api --> db[(SQLite<br/>one file, WAL)]
    api -->|fast model, now| ai[Model providers]
    jobs[Job worker<br/>in-process] -->|strong model, overnight| ai
    jobs --> db
```

- **API:** FastAPI, SQLAlchemy 2 (async) and Alembic on SQLite. One replica, by design (see
  [ADR 0001](docs/adr/0001-sqlite.md)). The Immich poller and the job queue run inside it.
- **Frontend:** Vue 3, Vite, Pinia and Tailwind, served by unprivileged nginx. It's an
  installable PWA, and there's a Capacitor iOS shell.
- **Deploy:** Kustomize manifests for k3s with default-deny NetworkPolicies, Pod Security
  `restricted`, read-only root filesystems and digest-pinned base images.

## Try it

The quickest look is demo mode: made-up data, three sign-ins, canned AI answers, no keys
needed.

```bash
cp .env.example .env
echo "TBR_DEMO=true" >> .env
echo "COOKIE_SECURE=false" >> .env   # plain http on localhost
docker compose up -d
```

Open <http://localhost:8090/tbr/>. The sign-in page lists the demo accounts.

### For real

1. `cp .env.example .env`. Set `TBR_MASTER_KEYS` (the command is in the file) and, on
   localhost only, `COOKIE_SECURE=false`.
2. `docker compose up -d` (add `--build` to run this checkout instead of a release)
3. Create the first admin:
   `docker compose exec api python -m app.cli create-admin --username you --display-name "You"`
4. Sign in and add an AI provider under **Administration › AI**. To have screenshots read from
   an album, connect Immich under **Account**.

To deploy on Kubernetes, see [deploy/README.md](deploy/README.md).

## Update

Each [release](https://github.com/shane-lockhoof07/tbr_app/releases) comes as two images for
PCs and ARM boards, `tbr-api` and `tbr-frontend`, always used at the same version.

**Administration › Updates** shows the version that runs. With an
[app-updater](https://github.com/shane-lockhoof07/updater) set up (Kubernetes), it also shows
whether there is a newer one, with a button to install it: it copies the database first and
puts the old version back if the new one isn't healthy. The button needs `TBR_UPDATER_URL` and
`TBR_UPDATER_TOKEN` (Secret `tbr-updater`).

By hand, back up first, then:

- **Docker Compose:** `git pull`, set `TBR_VERSION` in `.env`, `docker compose up -d`.
- **Kubernetes:** see [deploy/README.md](deploy/README.md#update).

The version before also runs on a database the new one has changed, so you can go back one
release.

**Back up** with Compose, while the app runs (and keep your `.env`, it holds the master key):

```bash
docker compose exec api ./docker-entrypoint.sh snapshot /tmp
docker compose cp api:/tmp/tbr-$(date -u +%F).db .
```

## Development

```bash
# API
cd api
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.lock pytest pytest-asyncio
pytest                      # ~200 tests, no network or keys needed

# Frontend, with hot reload (proxies /api to the API on :8091)
cd app && npm ci && npm run dev
npm test                    # shelf layout and title tests
```

`docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build` runs the API with
the source mounted and `--reload`.

The test suite includes:
- a generated access matrix, which calls every route as every role and checks every
  response
- schema-parity checks between the migrations and the models
- an end-to-end run of the two-pass reading with a fake model provider

## Security

This app is internet-facing in intent, so security is designed in, not bolted on:

- [Threat model](docs/threat-model.md): what's protected, from whom, and how.
- [Auth and roles](docs/auth-and-roles.md): sessions, CSRF, rate limits and the access
  rules.
- [AI routing](docs/ai-routing.md): providers, spend limits, encrypted keys and the
  outbound-request guard.
- [Decision records](docs/adr/).

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE), for the code and documentation. It doesn't cover the book cover art that appears in
the screenshots, which belongs to the books' publishers and artists.
