# Threat model

## What's worth protecting

| Asset | Why it matters |
|---|---|
| People's libraries and reading history | Personal; each library is private unless its owner shares it. |
| Screenshots in Immich | They live in a **personal photo library**. A bug here could expose any photo, not just book screenshots. |
| Photos uploaded in the app | Someone's own photos, which can show more than a book. |
| API keys saved in the app (AI providers, Immich, Kavita, Audiobookshelf) | Cost money or open a photo library. |
| AI spend | A stolen session or a loop could run up a bill. |
| The home network the app runs on | The API can make outbound requests, so it must not become a way into the LAN. |

## Who we defend against

1. **An internet stranger**, once the app is exposed (through a tunnel or reverse proxy):
   password guessing, session theft, CSRF, probing for other people's data.
2. **A signed-in user going beyond their role**: a viewer trying to write, a member reading
   a library nobody shared with them, anyone fetching an arbitrary Immich photo by id.
3. **A malicious or careless admin setting**: a provider or Immich URL that points at the
   LAN or cloud metadata (SSRF).
4. **Leaks through logs, errors or the repo**: keys in logs, stack traces in responses,
   secrets committed.

Out of scope: someone with root on the host, or with the master key and a copy of the
database. A compromised model provider is also out of scope beyond the fact that model output
is treated as untrusted data (validated against a schema, never executed).

## Controls

### Getting in
- argon2id password hashes; at least 10 characters; no hints or recovery questions.
- Sessions are random tokens. The cookie is HttpOnly, Secure and SameSite=Lax, and the
  database stores only the token's SHA-256 hash. They expire after 14 days idle or 30 days in
  total, and can be revoked ("sign out everywhere").
- Login rate limits: 5 failures per username and 20 attempts per client address, each per
  15 minutes. The client address is taken from exactly `FORWARDED_HOPS` trusted proxies,
  never from whatever header a client sends.
- Every state-changing request must carry `X-Requested-With: tbr`. A cross-site form can't
  set that header, and a cross-site `fetch` that sets it needs a CORS preflight, which is
  refused.

Details: [auth-and-roles.md](auth-and-roles.md).

### Staying in your lane
- One module (`api/app/auth/access.py`) decides who may read or write which books. Routes
  never filter by owner themselves.
- A book you may not see returns **404**, not 403, so ids can't be probed. A book you may see
  but not change (a shared library) returns 403.
- A screenshot is served only if a book you can read came from it. Immich keys never reach
  the browser; images are proxied.
- **Every route must declare an access policy.** A generated test reads the OpenAPI schema,
  calls every route as anonymous, viewer, member and admin, and fails on any route that's
  missing from the matrix.

### Outbound requests (SSRF)
- User-entered URLs (provider base URLs, Immich) may not contain credentials, a query
  string or a fragment. They must be `https` and resolve to a **public** address, unless
  the host is listed in `OUTBOUND_ALLOW_HOSTS`, which is set by whoever deploys the app,
  never from the UI. Private, loopback, link-local and VPN ranges are refused otherwise.
- They're checked when saved and again before each use.
- The NetworkPolicy enforces the same rule underneath. The API pod may reach DNS and public
  addresses on 443, and model-hub's pods on 8080 (the home GPU queue, which takes only
  requests that carry its app token), plus any LAN host an overlay explicitly adds.

The digital library ([library.md](library.md)) downloads files from fixed places: Gutenberg's
mirror and `archive.org`. Nobody can type in an address, redirects elsewhere are refused, and
Kavita and Audiobookshelf are only reached at the addresses the operator set. People can also
send files they own; those are limited in size, checked, and served only as EPUB downloads.

The e-reader link is the one thing besides sign-in and health that opens without a session: a
secret of 100 random bits in the address, stored as a hash. It lists and downloads the
household's e-books and nothing else, ends with the account or when replaced, and is masked in
the web server's and API's access logs. It is meant for plain http, so it can be read by anyone
who can watch the home network.

### Secrets
- Keys entered in the app are encrypted with AES-256-GCM under a master key that exists only
  in the cluster secret. The associated data binds each ciphertext to its row and field, so
  ciphertexts can't be swapped between rows. Keys are versioned for rotation, and the UI only
  ever shows the last four characters.
- A log filter masks key-shaped strings in every log line.
- Unhandled errors return a generic 500. Every API response is `Cache-Control: no-store`, but for files and pictures.
- gitleaks runs in CI. Test fixtures use obviously fake keys, marked as such.

### Cost
- Every model call is recorded with its token counts and estimated cost. A model with no
  known price is charged at the highest known rate, so the limit errs on the safe side.
- Each user has a monthly limit (default $5). When it's reached, new reads are refused and
  overnight jobs are retried a day later, without using up their retry attempts.

### The box itself
- Containers run as non-root with a read-only root filesystem, no capabilities and the
  `RuntimeDefault` seccomp profile. The namespace enforces Pod Security `restricted`.
- Default-deny NetworkPolicies; the API accepts traffic only from the frontend pod.
- Base images are pinned by digest, and Python dependencies are installed from a
  hash-locked `requirements.lock`.
- Strict Content-Security-Policy and the usual security headers, served by nginx.
- Images are size-, pixel- and format-checked before decoding (guards against decompression
  bombs). The type comes from the bytes, never the name.
- An uploaded photo (20 MB at most) is stored only as a re-encoded, shrunken JPEG, without its
  metadata, such as where it was taken. Its file name is an id the server makes, and it is
  served under the same rule as any screenshot. Uploads are off in the public demo, where
  visitors share an account.
- The audit log is append-only, enforced by database triggers. It records sign-ins, user and
  role changes, shares, settings and key changes.

## Known gaps

- Sessions and rate limits are in-process, which is fine for one replica (the design), but
  they reset on restart.
- No second factor yet. The plan is single sign-on (OIDC) via a self-hosted identity
  provider, which the `users.oidc_sub` column is reserved for.
- Model output is schema-validated but otherwise trusted for book titles. A hostile
  screenshot can at worst add odd book titles to a shelf, which then show up for review.
