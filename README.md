# TBR

A self-hosted "to be read" list that fills itself. Screenshot a book recommendation on your
phone, drop it in a photo album, and the books in it appear on your shelf: read by a fast
vision model right away, then re-read overnight by a stronger one that corrects the first
pass.

Built to run on a Raspberry Pi 5 under k3s, for a household: several people, each with their
own library, who can share read-only with each other.

![The shelf](docs/images/shelf.png)

## What it does

- **Shelves:** To Be Read and My Library, with search, sorting, series grouping, ratings and
  read/listened tracking. Covers and metadata come from Open Library.
- **Screenshots become books:** the app watches an album in your [Immich](https://immich.app)
  photo library. Each new screenshot goes to a vision model, which lists the books in it.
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
docker compose up -d --build
```

Open <http://localhost:8090/tbr/>. The sign-in page lists the demo accounts.

### For real

1. `cp .env.example .env`. Set `TBR_MASTER_KEYS` (the command is in the file) and, on
   localhost only, `COOKIE_SECURE=false`.
2. `docker compose up -d --build`
3. Create the first admin:
   `docker compose exec api python -m app.cli create-admin --username you --display-name "You"`
4. Sign in. Add an AI provider under **Administration › AI** and connect Immich under
   **Account**.

To deploy on Kubernetes, see [deploy/README.md](deploy/README.md).

## Development

```bash
# API
cd api
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.lock pytest pytest-asyncio
pytest                      # ~200 tests, no network or keys needed

# Frontend, with hot reload (proxies /api to the API on :8091)
cd app && npm ci && npm run dev
```

`docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d` runs the API with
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
