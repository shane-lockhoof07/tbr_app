"""The updater client, against a small stand-in."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.updates import UpdateError, Updates

REPO = "someone/app"


@pytest.fixture
def updater():
    state = {"answer": (200, {}), "asked": []}

    class Handler(BaseHTTPRequestHandler):
        def _reply(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            state["asked"].append((self.command, self.path, body))
            code, answer = state["answer"]
            if self.headers["Authorization"] != "Bearer tok":
                code, answer = 401, {"error": "no"}
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(answer).encode())

        do_GET = do_POST = _reply

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["client"] = Updates("v1.0.0", REPO, f"http://127.0.0.1:{server.server_port}/", "tok", "update.sh --version {version}")
    yield state
    server.shutdown()
    server.server_close()


def test_without_an_updater():
    u = Updates("v1.0.0", REPO, command="update.sh --version {version}")
    v = u.view()
    assert v["status"] is None and not v["unreachable"] and v["command"].endswith("VERSION")
    with pytest.raises(UpdateError) as e:
        u.start("v1.1.0")
    assert e.value.status == 409


def test_shows_the_newest_release(updater):
    updater["answer"] = 200, {"latest": "v1.1.0", "can_update": True, "release_url": "https://github.com/x"}
    v = updater["client"].view()
    assert v["status"]["can_update"] and v["command"].endswith(" v1.1.0")
    # What it sends is put into a link and a command to copy.
    updater["answer"] = 200, {"latest": "v9; rm -rf /", "release_url": "javascript:alert(1)"}
    v = updater["client"].view()
    assert v["status"]["release_url"] == "" and v["command"].endswith(" VERSION")


def test_starts_the_update(updater):
    with pytest.raises(UpdateError) as e:
        updater["client"].start("latest")
    assert e.value.status == 400 and not updater["asked"]
    updater["answer"] = 202, {"id": "1"}
    updater["client"].start("v1.1.0")
    assert updater["asked"] == [("POST", "/v1/app/update", b'{"to": "v1.1.0"}')]
    updater["answer"] = 409, {"error": "busy", "code": "busy"}
    with pytest.raises(UpdateError) as e:
        updater["client"].start("v1.1.0")
    assert (e.value.status, e.value.message) == (409, "Not updating: busy")


def test_an_updater_in_trouble(updater):
    updater["answer"] = 500, {}
    assert updater["client"].view()["unreachable"]
    with pytest.raises(UpdateError) as e:
        updater["client"].start("v1.1.0")
    assert e.value.status == 502
    gone = Updates("v1.0.0", REPO, "http://127.0.0.1:9", "tok")
    assert gone.view()["unreachable"]
