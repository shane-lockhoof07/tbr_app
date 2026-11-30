# Secrets

One secret, consumed by the API pod. (The database is a SQLite file on the API's own
volume, so there are no database credentials.)

| Secret | Keys | Used for |
|---|---|---|
| `tbr-api-credentials` | `tbr_master_keys`, `immich_api_key`, `anthropic_api_key`, `google_books_api_key` | Encrypting keys saved in the app; the optional instance-wide Immich and Anthropic keys |

## Create them on the cluster

`deploy/k8s/secrets.example.yaml` is committed with **placeholder values only** so the shape is
documented. Do not put real values in it — create the secrets directly instead, so nothing
sensitive reaches git:

```bash
kubectl create namespace tbr-app          # if it does not exist yet

kubectl create secret generic tbr-api-credentials -n tbr-app \
  --from-literal=tbr_master_keys="1:$(openssl rand -base64 32)" \
  --from-literal=immich_api_key='' \
  --from-literal=anthropic_api_key='' \
  --from-literal=google_books_api_key=''
```

`tbr_master_keys` encrypts the API keys people save in the app (AI providers, their own
Immich). Keep a copy somewhere safe: losing it means re-entering those keys, not losing books.
To rotate it, see `api/app/crypto.py`.

The Immich and Anthropic keys are optional: both can be set in the app instead, which is
the recommended way.

`google_books_api_key` is unused — the app resolves metadata through Open Library, which
needs no key. It stays in the secret so the manifest does not need
editing if a Google Books provider is added back.

## Rotate a key

```bash
kubectl create secret generic tbr-api-credentials -n tbr-app \
  --from-literal=immich_api_key='NEW' \
  --from-literal=anthropic_api_key='...' \
  --from-literal=google_books_api_key='' \
  --dry-run=client -o yaml | kubectl apply -f -

kubectl rollout restart deployment/api -n tbr-app
```

The restart is required: environment variables are read at container start, so an updated
secret does not reach a running pod on its own.

## Local development

Docker Compose reads the same variable names from a gitignored `.env`, so no code differs
between local and deployed. Copy `.env.example` and fill in the values.

## Where the keys come from

- **Immich** — Immich UI → Account Settings → API Keys → New API Key
- **Anthropic** — console.anthropic.com → API Keys
