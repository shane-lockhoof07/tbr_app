"""The version of this app, and newer ones, through an app-updater.

app-updater (github.com/shane-lockhoof07/updater) watches this app's GitHub
releases and installs the newest one when asked. The token works for this app
only, and only for its newest release. Without one, the page shows how to
update by hand.
"""

import json
import logging
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

log = logging.getLogger(__name__)
RELEASE = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):  # it would carry the token along
        return None


class UpdateError(Exception):
    """Why an update didn't start: an HTTP status and a message for people."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


@dataclass(frozen=True)
class Updates:
    version: str
    repo: str  # owner/name on GitHub
    url: str = ""
    token: str = ""
    command: str = ""  # this install's way to update by hand; {version} is filled in
    guide: str = "#update"

    def view(self) -> dict:
        """For the page. Never fails: an updater that doesn't answer is a state."""
        out = {
            "version": self.version, "command": self._command(None), "backs_up": True,
            "releases_url": f"https://github.com/{self.repo}/releases",
            "guide_url": f"https://github.com/{self.repo}{self.guide}",
            "unreachable": False, "status": None,
        }
        if not (self.url and self.token):
            return out
        try:
            status = self._ask("GET", "/v1/app", timeout=8)
        except (OSError, ValueError) as exc:
            log.warning("asking the updater: %s", exc)
            return out | {"unreachable": True}
        if not str(status.get("release_url") or "").startswith("https://"):  # it becomes a link
            status["release_url"] = ""
        return out | {"status": status, "command": self._command(status.get("latest"))}

    def start(self, to: str) -> None:
        """Ask for the update to this version, the one the person saw."""
        if not (self.url and self.token):
            raise UpdateError(409, "No updater is set up")
        if not RELEASE.fullmatch(to):
            raise UpdateError(400, "That isn't a version")
        try:
            self._ask("POST", "/v1/app/update", {"to": to}, timeout=18)
        except urllib.error.HTTPError as exc:
            log.warning("the updater said no: %s", exc)
            try:
                why = json.loads(exc.read(1 << 16))["error"]
            except (ValueError, KeyError, TypeError):
                why = f"it answered {exc.code}"
            raise UpdateError(409 if exc.code == 409 else 502, f"Not updating: {why}") from exc
        except (OSError, ValueError) as exc:
            log.warning("asking the updater: %s", exc)
            raise UpdateError(502, "The updater didn't answer") from exc

    def _command(self, version: str | None) -> str:
        # Shown to be copied, so anything that isn't plainly a version stays out.
        if not version or not RELEASE.fullmatch(version):
            version = "VERSION"
        return self.command.replace("{version}", version)

    def _ask(self, method: str, path: str, body: dict | None = None, *, timeout: float) -> dict:
        request = urllib.request.Request(
            self.url.rstrip("/") + path, method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        # No proxies: the updater is in the same cluster.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects)
        with opener.open(request, timeout=timeout) as response:
            answer = json.loads(response.read(1 << 20))
        if not isinstance(answer, dict):
            raise ValueError("unexpected answer")
        return answer
