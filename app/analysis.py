"""Pure string-analysis functions.

Every analysis takes the input text and returns a JSON-serialisable result.
Functions are deliberately side-effect free, so they can be unit-tested in
isolation and reused without the web layer. Adding an analysis means adding a
function here plus one entry in ``ANALYSIS_DESCRIPTIONS`` — nothing else
changes (see app/main.py, which validates query parameters against the keys).
"""

import re
from collections import Counter
from collections.abc import Callable
from functools import partial
from typing import Any

from app.config import Settings

# A "word" for top_words: runs of unicode letters/digits optionally joined by
# apostrophes (so "don't" survives as one token); underscores excluded.
_WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)*")

# A sentence end: one or more of . ! ? followed by whitespace or end-of-string.
# The lookahead means "3.14" does not count as a sentence end.
_SENTENCE_END_RE = re.compile(r"[.!?]+(?=\s|$)")


def word_count(text: str) -> int:
    """Number of whitespace-separated tokens."""
    return len(text.split())


def char_count(text: str) -> dict[str, int]:
    """Total character count and the count excluding whitespace."""
    return {
        "total": len(text),
        "excluding_whitespace": sum(1 for c in text if not c.isspace()),
    }


def sentence_count(text: str) -> int:
    """Number of sentences, by terminating punctuation (. ! ?).

    Approximation by design (documented in the README): punctuation-based, so
    "3.14" is not a sentence end. A non-empty text with no terminator counts
    as one sentence — a run of words is treated as a single thought.
    """
    count = len(_SENTENCE_END_RE.findall(text))
    if count == 0 and text.strip():
        return 1
    return count


def reading_time(text: str, wpm: int = 220) -> dict[str, Any]:
    """Estimated reading time in minutes at the given words-per-minute rate."""
    words = len(text.split())
    minutes = round(words / wpm, 1) if wpm > 0 else 0.0
    return {"minutes": minutes, "words": words, "wpm": wpm}


def top_words(text: str, n: int = 5) -> list[dict[str, Any]]:
    """The ``n`` most frequent words, case-insensitive, punctuation stripped.

    Ties are broken by first appearance in the text (documented behaviour of
    ``Counter.most_common``), not guessed at silently.
    """
    counts = Counter(_WORD_RE.findall(text.lower()))
    return [{"word": word, "count": count} for word, count in counts.most_common(n)]


# Human-readable description per analysis; also the source of truth for the
# list of valid values surfaced in error messages and the OpenAPI docs.
ANALYSIS_DESCRIPTIONS: dict[str, str] = {
    "word_count": "Number of words in the text.",
    "char_count": "Total and non-whitespace character counts.",
    "sentence_count": "Number of sentences (punctuation-based approximation).",
    "reading_time": "Estimated reading time in minutes.",
    "top_words": "The most frequent words, with counts.",
}


def build_analyses(settings: Settings) -> dict[str, Callable[[str], Any]]:
    """Bind config-dependent analyses to concrete callables.

    Returns ``name -> function(text)``. Config values (reading speed) are
    baked in here rather than read globally, keeping the functions pure and
    the wiring explicit — and testable with a fake settings object.
    """
    return {
        "word_count": word_count,
        "char_count": char_count,
        "sentence_count": sentence_count,
        "reading_time": partial(reading_time, wpm=settings.reading_wpm),
        "top_words": top_words,
    }
