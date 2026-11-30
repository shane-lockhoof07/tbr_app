"""Source files must be valid UTF-8 (a Windows editor once wrote cp1252)."""

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TEXT_SUFFIXES = {".py", ".js", ".mjs", ".vue", ".md", ".yaml", ".yml", ".toml", ".sh", ".json", ".css", ".html", ".conf", ".ini", ".mako"}


def test_tracked_text_files_are_utf8():
    files = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=REPO, capture_output=True, text=True, check=True,
    ).stdout.split()
    bad = []
    for name in files:
        path = REPO / name
        if path.suffix in TEXT_SUFFIXES and path.is_file():
            try:
                path.read_bytes().decode("utf-8")
            except UnicodeDecodeError as exc:
                bad.append(f"{name}: {exc}")
    assert not bad, bad
