"""Unit tests for the pure analysis functions (app/analysis.py).

No web layer involved: each function is called directly with edge-case
inputs (empty, whitespace-only, unicode, punctuation-heavy text).
"""

import pytest

from app.analysis import (
    ANALYSIS_DESCRIPTIONS,
    build_analyses,
    char_count,
    reading_time,
    sentence_count,
    top_words,
    word_count,
)
from app.config import Settings


class TestWordCount:
    def test_simple_sentence(self):
        assert word_count("hello world") == 2

    def test_empty_string(self):
        assert word_count("") == 0

    def test_whitespace_only(self):
        assert word_count("   \t\n  ") == 0

    def test_unicode_words(self):
        assert word_count("héllo wörld ünïcode") == 3

    def test_punctuation_stays_attached(self):
        # "hello," is one token: splitting is whitespace-based, not linguistic.
        assert word_count("hello, world!") == 2

    def test_newlines_and_tabs_separate_words(self):
        assert word_count("one\ntwo\tthree") == 3


class TestCharCount:
    def test_total_and_excluding_whitespace(self):
        assert char_count("ab cd") == {"total": 5, "excluding_whitespace": 4}

    def test_empty_string(self):
        assert char_count("") == {"total": 0, "excluding_whitespace": 0}

    def test_mixed_whitespace_kinds(self):
        # spaces, tabs and newlines all count as whitespace
        assert char_count("a b\tc\nd") == {"total": 7, "excluding_whitespace": 4}

    def test_unicode_characters_count_as_one(self):
        assert char_count("héllo")["total"] == 5


class TestSentenceCount:
    def test_basic_terminators(self):
        assert sentence_count("One. Two! Three?") == 3

    def test_repeated_terminators_count_once(self):
        assert sentence_count("Really?! Yes!") == 2

    def test_decimal_is_not_a_sentence_end(self):
        assert sentence_count("Pi is approximately 3.14") == 1  # no terminator -> one thought

    def test_non_empty_without_terminator_counts_as_one(self):
        assert sentence_count("hello world") == 1

    def test_empty_string(self):
        assert sentence_count("") == 0

    def test_whitespace_only(self):
        assert sentence_count("   ") == 0

    def test_terminator_at_end_of_string(self):
        assert sentence_count("Done.") == 1


class TestReadingTime:
    def test_known_rate(self):
        text = " ".join(["word"] * 440)
        assert reading_time(text)["minutes"] == 2.0

    def test_rounding_to_one_decimal(self):
        text = " ".join(["word"] * 100)  # 100/220 = 0.4545...
        assert reading_time(text)["minutes"] == 0.5

    def test_empty_text(self):
        assert reading_time("") == {"minutes": 0.0, "words": 0, "wpm": 220}

    def test_custom_rate(self):
        text = " ".join(["word"] * 110)
        assert reading_time(text, wpm=110)["minutes"] == 1.0


class TestTopWords:
    def test_frequency_order(self):
        result = top_words("the cat and the dog and the bird")
        assert result[0] == {"word": "the", "count": 3}
        assert {"word": "and", "count": 2} in result

    def test_case_insensitive(self):
        assert top_words("The the THE") == [{"word": "the", "count": 3}]

    def test_apostrophes_preserved(self):
        assert top_words("don't don't") == [{"word": "don't", "count": 2}]

    def test_unicode_words_not_mangled(self):
        # regression: the old ASCII-only regex truncated "café" to "caf"
        result = top_words("café CAFÉ thé tea")
        assert {"word": "café", "count": 2} in result
        assert {"word": "thé", "count": 1} in result

    def test_fewer_words_than_n(self):
        assert top_words("one two") == [
            {"word": "one", "count": 1},
            {"word": "two", "count": 1},
        ]

    def test_empty_text(self):
        assert top_words("") == []

    def test_ties_broken_by_first_appearance(self):
        # documented behaviour of Counter.most_common, asserted so it can't drift
        result = top_words("zebra apple zebra apple")
        assert [item["word"] for item in result] == ["zebra", "apple"]

    def test_n_limits_results(self):
        assert len(top_words("a b c d e f g", n=3)) == 3


class TestConfigValidation:
    def test_nonsense_values_fail_loudly_at_startup(self):
        # README claims bad config fails loudly — gt=0 constraints make it true.
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            Settings(max_input_chars=0)
        with pytest.raises(ValidationError):
            Settings(reading_wpm=-10)


class TestBuildAnalyses:
    def test_registry_covers_all_described_analyses(self):
        # main.py validates query params against ANALYSIS_DESCRIPTIONS keys;
        # if these drift apart, users get confusing 422s.
        assert sorted(build_analyses(Settings()).keys()) == sorted(ANALYSIS_DESCRIPTIONS.keys())

    def test_reading_time_uses_configured_wpm(self):
        analyses = build_analyses(Settings(reading_wpm=110))
        text = " ".join(["word"] * 220)
        assert analyses["reading_time"](text)["minutes"] == 2.0

    def test_all_functions_accept_plain_text(self):
        analyses = build_analyses(Settings())
        for name, func in analyses.items():
            assert func("Sample text. Two sentences!") is not None, name
