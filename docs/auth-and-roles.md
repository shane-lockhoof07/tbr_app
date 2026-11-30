# Auth and roles

## Roles

| Role | Own library | Read shared libraries | Share own library | Manage users and AI settings |
|---|---|---|---|---|
| **admin** | yes | yes | yes | yes |
| **member** | yes | yes | yes | no |
| **viewer** | no | yes | — | no |

Admins have their own library like anyone else. Being an admin doesn't let you read other
people's libraries: that takes a share, the same as for anyone.

Sharing is per library and read-only. The owner grants it by username, and either side can
end it.

## Sign-in and sessions

- `POST /api/auth/login` checks the password (argon2id) and sets a session cookie: HttpOnly,
  Secure, SameSite=Lax.
- The cookie holds a random token; the `user_sessions` table holds only its SHA-256 hash, so
  a database leak doesn't hand out live sessions.
- A session ends after 14 days unused or 30 days in total, on sign-out, on "sign out
  everywhere", on a password change (other sessions), or when an admin deactivates the user.
- Every failed sign-in costs the same time whether the username exists or not, so usernames
  can't be found that way.

### Rate limits
| Limit | Default | Defends against |
|---|---|---|
| Failed logins per username | 5 per 15 min | guessing one account from many addresses |
| Login attempts per client address | 20 per 15 min | spraying many accounts from one place |

The client address is the one seen `FORWARDED_HOPS` proxies back. Uvicorn runs with
`--no-proxy-headers`, so a client can't spoof it with its own `X-Forwarded-For`.

### CSRF
Every request that isn't GET, HEAD or OPTIONS must send `X-Requested-With: tbr`. Browsers
won't let a cross-site page add that header without a CORS preflight, and CORS is closed
(same-origin through the nginx proxy). SameSite=Lax is the second layer.

## How access is decided

`api/app/auth/access.py` is the only place that decides which books a user can see:

- `visible_books(user)`: their own, plus libraries shared with them.
- `readable_book` returns **404** for anything outside that set, so ids can't be probed.
- `writable_book` returns **403** for a book they can see but not change (a shared one, or
  any book for a viewer).
- `asset_visible` lets a screenshot through only if a book the user can read came from it.

Admin-only routes use `require_role(Role.admin)`.

## The access matrix test

`api/tests/test_access_matrix.py` builds its list of routes from the app's OpenAPI schema.
Every route must be listed with a policy (public, book read, book write, admin, and so on),
so a new route without one fails the build. Then:
- every non-public route is called signed out and must return 401
- every book route is called by the owner, another member, a viewer and an admin, first
  without a share (404 for everyone but the owner) and then with one (reads 200, writes
  403)
- admin routes are refused to everyone else

## First admin

```bash
python -m app.cli create-admin --username alice --display-name "Alice"
```

It prompts for the password, or reads `TBR_ADMIN_PASSWORD` for scripted setups. On a
database migrated from the single-user version, it claims the existing library instead of
starting an empty one.

## Demo mode

With `TBR_DEMO=true`, three accounts with published passwords exist (`reader`, `guest`,
`admin`). Everything that would let a visitor lock others out or reach outside is refused:
password changes, user management, AI and Immich settings, and shares. Requests are rate
limited per address, and the data resets nightly.
