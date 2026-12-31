"""Unit tests for screenshot extraction parsing.

No network: these cover how the model's tool output is turned into candidates,
which is where malformed or partial responses have to be survived.

    python -m pytest tests/test_extract.py
"""

import threading

import pytest

from app.services import extract, images
from app.services.extract import _media_type, parse_tool_input


async def test_photos_are_decoded_beside_the_event_loop(monkeypatch):
    """Or every request waits while a large one is made smaller."""
    where = []

    def prepare(_data):
        where.append(threading.current_thread())
        raise images.BadImage("no")

    monkeypatch.setattr(images, "prepare", prepare)
    with pytest.raises(extract.ExtractionUnavailable):
        await extract.extract_books(b"x", user_id=None)
    assert where and where[0] is not threading.main_thread()


class TestParseToolInput:
    def test_reads_context_and_books(self):
        e = parse_tool_input(
            {
                "context": {
                    "kind": "caption_text",
                    "text_content": "5 greek mythology retellings",
                    "theme": "greek mythology",
                    "notes": "no covers visible",
                },
                "books": [
                    {
                        "title": "Circe",
                        "author": "Madeline Miller",
                        "evidence": "caption line 2",
                        "confidence": 0.9,
                    }
                ],
            }
        )
        assert e.kind == "caption_text"
        assert e.theme == "greek mythology"
        assert e.found_books
        assert e.books[0].title == "Circe"

    def test_drops_books_with_no_title(self):
        # Without a title there is nothing to look up.
        e = parse_tool_input(
            {"context": {}, "books": [{"title": "  ", "author": "X"}, {"title": "Dune"}]}
        )
        assert [b.title for b in e.books] == ["Dune"]

    def test_missing_author_becomes_none_not_empty_string(self):
        e = parse_tool_input({"context": {}, "books": [{"title": "Dune", "author": ""}]})
        assert e.books[0].author is None

    def test_confidence_is_clamped_and_coerced(self):
        e = parse_tool_input(
            {
                "context": {},
                "books": [
                    {"title": "A", "confidence": 5},
                    {"title": "B", "confidence": -1},
                    {"title": "C", "confidence": "nonsense"},
                ],
            }
        )
        assert [b.confidence for b in e.books] == [1.0, 0.0, 0.0]

    def test_empty_book_list_is_a_valid_outcome(self):
        e = parse_tool_input({"context": {"kind": "no_books"}, "books": []})
        assert not e.found_books
        assert e.kind == "no_books"

    def test_survives_a_completely_empty_payload(self):
        e = parse_tool_input({})
        assert e.kind == "other"
        assert e.books == []

    def test_collapses_whitespace_in_titles(self):
        e = parse_tool_input({"context": {}, "books": [{"title": "The\n  Hobbit "}]})
        assert e.books[0].title == "The Hobbit"


class TestMediaTypeSniffing:
    def test_detects_common_formats(self):
        assert _media_type(b"\xff\xd8\xff\xe0rest") == "image/jpeg"
        assert _media_type(b"\x89PNG\r\n\x1a\nrest") == "image/png"
        assert _media_type(b"RIFF____WEBPrest") == "image/webp"

    def test_falls_back_rather_than_raising(self):
        assert _media_type(b"unknown") == "image/jpeg"
        assert _media_type(b"") == "image/jpeg"
