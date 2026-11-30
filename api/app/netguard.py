"""Outbound URL checks for addresses that users type in (SSRF defence).

Admins can point the app at an AI endpoint, and users at their Immich server.
Without a check, "base URL" is a way to make the server fetch anything it can
reach: the cloud metadata service, the Kubernetes API, other pods, the
router's admin page.

Rules:
- https only, except hosts named in `OUTBOUND_ALLOW_HOSTS`, which may also
  use http and may resolve to private addresses (the Ollama box on
  Tailscale, Immich on the LAN).
- Every other host must resolve only to public addresses.
- Checked when the URL is saved *and* again before each call, so a hostname
  later repointed at an internal address is caught at use time.

Residual risk, accepted and documented in the threat model: DNS can change
between this check and the connection (rebinding). Pinning the resolved
address would close it; for an admin-only setting on a single-user-family
server, the re-check at call time is the proportionate control.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit

ENV_VAR = "OUTBOUND_ALLOW_HOSTS"

# Never reachable, allowlisted or not.
ALWAYS_BLOCKED = [
    ipaddress.ip_network("169.254.0.0/16"),  # link-local, incl. cloud metadata
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("224.0.0.0/4"),  # multicast
    ipaddress.ip_network("ff00::/8"),
]


class BlockedURL(ValueError):
    pass


def allowed_hosts() -> set[str]:
    return {
        h.strip().lower() for h in os.environ.get(ENV_VAR, "").split(",") if h.strip()
    }


def _resolve(host: str, port: int) -> list[ipaddress._BaseAddress]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise BlockedURL(f"cannot resolve {host}") from exc
    return [ipaddress.ip_address(info[4][0].split("%")[0]) for info in infos]


def check(url: str, *, resolve=None) -> str:
    """Return the URL (normalized, no trailing slash) or raise BlockedURL."""
    resolve = resolve or _resolve
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        raise BlockedURL("must be an http(s) URL with a host")
    if parts.username or parts.password:
        raise BlockedURL("credentials in the URL are not allowed")
    if parts.query or parts.fragment:
        raise BlockedURL("no query string or fragment")

    allowlisted = host in allowed_hosts()
    if parts.scheme == "http" and not allowlisted:
        raise BlockedURL(f"http is only allowed for hosts in {ENV_VAR}")

    port = parts.port or (443 if parts.scheme == "https" else 80)
    for addr in resolve(host, port):
        if any(addr in net for net in ALWAYS_BLOCKED):
            raise BlockedURL(f"{host} resolves to a blocked address")
        if not allowlisted and not addr.is_global:
            raise BlockedURL(
                f"{host} resolves to a private address; add it to {ENV_VAR} if intended"
            )
    return url.strip().rstrip("/")
