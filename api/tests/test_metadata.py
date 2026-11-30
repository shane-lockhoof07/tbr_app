"""Unit tests for the metadata service.

Run offline — no network. The genre and study-guide rules are fiddly enough
that the cases below are worth pinning down; several were found by checking
real Open Library responses and getting a wrong answer.

    python -m pytest tests/test_metadata.py
"""

from app.services.metadata import (
    genre_from_theme,
    looks_like_study_guide,
    normalize_genre,
    parse_doc,
    title_similarity,
)


class TestNormalizeGenre:
    def test_none_and_empty(self):
        assert normalize_genre(None) is None
        assert normalize_genre([]) is None

    def test_unmatched_subjects_return_none(self):
        assert normalize_genre(["basket weaving", "macrame"]) is None

    def test_science_fiction_beats_fantasy_when_better_supported(self):
        # Dune carries both tags; the one with more supporting subjects wins.
        assert (
            normalize_genre(
                [
                    "fantasy fiction",
                    "science fiction",
                    "american science fiction",
                    "fiction, science fiction, general",
                ]
            )
            == "Science Fiction"
        )

    def test_bare_science_does_not_claim_science_fiction(self):
        # "science" is a substring of "science fiction" — the Science rule must
        # not swallow every sci-fi novel.
        assert normalize_genre(["science fiction", "space flight"]) == "Science Fiction"

    def test_popular_science_still_maps_to_science(self):
        assert normalize_genre(["popular science", "astronomy"]) == "Science"

    def test_specific_genre_beats_broad_fiction_catch_all(self):
        # "fiction" appears in far more subject strings than "horror" does, so
        # the catch-alls are only consulted when nothing specific matched.
        assert (
            normalize_genre(["fiction", "fiction, general", "horror", "fiction, horror"])
            == "Horror"
        )

    def test_catch_all_used_when_nothing_specific_matches(self):
        assert normalize_genre(["fiction", "fiction, general"]) == "Literary Fiction"


class TestStudyGuideFilter:
    def test_flags_summaries_and_guides(self):
        assert looks_like_study_guide({"title": "Summary of Project Hail Mary"})
        assert looks_like_study_guide({"title": "Dune: A Study Guide"})
        assert looks_like_study_guide(
            {"title": "Educated", "subtitle": "Conversation Starters"}
        )

    def test_flags_by_publisher_and_author(self):
        assert looks_like_study_guide({"title": "Sapiens", "publisher": ["IRB Media"]})
        assert looks_like_study_guide(
            {"title": "Atomic Habits", "author_name": ["Instaread Summaries"]}
        )

    def test_keeps_real_books_with_those_words(self):
        # These are genuine titles, not cash-ins.
        assert not looks_like_study_guide({"title": "A Brief History of Time"})
        assert not looks_like_study_guide({"title": "Dune", "publisher": ["Ace Books"]})
        assert not looks_like_study_guide({"title": "The Summer Book"})


class TestParseDoc:
    def test_picks_isbn13_and_isbn10(self):
        parsed = parse_doc(
            {"title": "X", "isbn": ["0593135202", "9780593135204", "junk"]}
        )
        assert parsed["isbn13"] == "9780593135204"
        assert parsed["isbn10"] == "0593135202"

    def test_appends_subtitle_to_title(self):
        parsed = parse_doc({"title": "Sapiens", "subtitle": "A Brief History"})
        assert parsed["title"] == "Sapiens: A Brief History"

    def test_does_not_duplicate_subtitle_already_in_title(self):
        parsed = parse_doc(
            {"title": "Sapiens: A Brief History", "subtitle": "A Brief History"}
        )
        assert parsed["title"] == "Sapiens: A Brief History"

    def test_cover_urls_only_when_cover_id_present(self):
        assert parse_doc({"title": "X"})["cover_url_thumb"] is None
        parsed = parse_doc({"title": "X", "cover_i": 123})
        assert parsed["cover_url_thumb"].endswith("/123-M.jpg")
        assert parsed["cover_url"].endswith("/123-L.jpg")

    def test_missing_fields_are_none_not_errors(self):
        parsed = parse_doc({"title": "Bare"})
        assert parsed["authors"] == []
        assert parsed["page_count"] is None
        assert parsed["publisher"] is None


class TestTitleSimilarity:
    def test_identical_titles_score_one(self):
        assert title_similarity("Project Hail Mary", "Project Hail Mary") == 1.0

    def test_punctuation_and_case_ignored(self):
        assert title_similarity("The Martian!", "the martian") == 1.0

    def test_unrelated_titles_score_zero(self):
        assert title_similarity("Dune", "Sapiens") == 0.0

    def test_partial_overlap_scores_between(self):
        score = title_similarity("Project Hail Mary", "Project Hail Mary: A Novel")
        assert 0.0 < score < 1.0

    def test_empty_input_is_safe(self):
        assert title_similarity("", "Dune") == 0.0


class TestTitleSimilarityContainment:
    """Subtitles must not lose to unrelated titles.

    Searching "Babel" once resolved to "Babel-17" — a different book — because
    plain token overlap scored the real "Babel: Or the Necessity of Violence"
    at 0.17 against Babel-17's 0.50.
    """

    def test_leading_subtitle_beats_numeric_variant(self):
        real = title_similarity("Babel", "Babel: Or the Necessity of Violence")
        other = title_similarity("Babel", "Babel-17")
        assert real > other, f"{real} should beat {other}"

    def test_exact_match_still_wins_outright(self):
        assert title_similarity("Circe", "Circe") == 1.0
        assert title_similarity("Circe", "Circe") > title_similarity(
            "Circe", "Circe's Palace"
        )

    def test_numeric_suffix_is_a_different_book(self):
        # "Dune 2" is not a subtitled edition of "Dune".
        assert title_similarity("Dune", "Dune 2") < title_similarity(
            "Dune", "Dune Messiah"
        )

    def test_longer_subtitles_score_slightly_lower(self):
        short = title_similarity("Sapiens", "Sapiens: A Brief History")
        long = title_similarity("Sapiens", "Sapiens: A Brief History of Humankind Vol 2")
        assert short > long

    def test_unrelated_titles_still_score_zero(self):
        assert title_similarity("Dune", "The Martian") == 0.0


class TestGenreFromTheme:
    def test_maps_common_booktok_phrasings(self):
        assert genre_from_theme("greek mythology retellings") == "Fantasy"
        assert genre_from_theme("cozy fantasy recs") == "Fantasy"
        assert genre_from_theme("spicy romance") == "Romance"
        assert genre_from_theme("dark academia fantasy") == "Fantasy"

    def test_returns_none_when_nothing_matches(self):
        assert genre_from_theme("books that made me sob") is None
        assert genre_from_theme("") is None
        assert genre_from_theme(None) is None
