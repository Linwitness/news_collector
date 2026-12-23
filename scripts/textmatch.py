"""
textmatch.py — Keyword and title matching shared by the news and paper fetchers.
"""

import functools
import re

STOPWORDS = {"with", "from", "using", "based", "under", "their", "toward", "towards", "into",
             "via", "for", "and", "the", "of", "in", "on", "a", "an", "to", "by", "at", "as"}


@functools.lru_cache(maxsize=None)
def keyword_pattern(kw: str) -> re.Pattern:
    """Whole-word match (plural allowed). Short all-caps acronyms (ITER, MHD,
    LLM) are case-sensitive so they don't match "iteration" or "mhd"-like words.
    "Iran|Iranian" is one keyword with alternatives."""
    flags = 0 if (kw.isupper() and len(kw) <= 6) else re.IGNORECASE
    words = "|".join(re.escape(w.strip()) for w in kw.split("|"))
    return re.compile(r"(?<![A-Za-z0-9])(?:" + words + r")s?(?![A-Za-z0-9])", flags)


def title_words(title: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 2 and w not in STOPWORDS}


def same_work(a: set, b: set) -> bool:
    """Titles that share most of their words are versions of one work (e.g. a
    preprint, its dataset and its journal paper, or one wire story in two outlets)."""
    if len(a) < 4 or len(b) < 4:
        return False
    return len(a & b) / len(a | b) >= 0.6


def strip_outlet(title: str) -> str:
    """Drop the " - Reuters" that Google News adds to its titles."""
    return re.sub(r"\s+-\s+[^-]{2,60}$", "", title)
