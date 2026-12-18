"""Pure string-analysis functions: text in, JSON-serialisable result out.

Side-effect free and web-layer free, so they unit-test in isolation. Adding an
analysis = one function here + one ``ANALYSIS_DESCRIPTIONS`` entry."""

import re
from collections import Counter
from collections.abc import Callable
from functools import partial
from typing import Any

from app.config import Settings

# "word" for top_words: unicode letters/digits, apostrophes inside ("don't" =
# one token), underscores excluded.
_WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)*")

# sentence end: .!? followed by whitespace/end — the lookahead keeps "3.14"
# from counting as a full stop.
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
    """Sentences by terminating punctuation; non-empty text without one counts
    as a single sentence."""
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
    """The ``n`` most frequent words, case-insensitive; ties broken by first
    appearance (``Counter.most_common`` behaviour)."""
    counts = Counter(_WORD_RE.findall(text.lower()))
    return [{"word": word, "count": count} for word, count in counts.most_common(n)]


# source of truth for valid analysis names (error details + OpenAPI docs)
ANALYSIS_DESCRIPTIONS: dict[str, str] = {
    "word_count": "Number of words in the text.",
    "char_count": "Total and non-whitespace character counts.",
    "sentence_count": "Number of sentences (punctuation-based approximation).",
    "reading_time": "Estimated reading time in minutes.",
    "top_words": "The most frequent words, with counts.",
}


def build_analyses(settings: Settings) -> dict[str, Callable[[str], Any]]:
    """Bind config-dependent analyses (reading speed) to callables — config is
    injected here, never read globally, so the functions stay pure."""
    return {
        "word_count": word_count,
        "char_count": char_count,
        "sentence_count": sentence_count,
        "reading_time": partial(reading_time, wpm=settings.reading_wpm),
        "top_words": top_words,
    }
