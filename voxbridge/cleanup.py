"""Deterministic filler-word cleanup for final transcripts.

Opt-in post-processing: when a profile sets a top-level ``"fillers"``
key, the final recognized text is cleaned before translation and
synthesis. Partial captions never use it and verbatim transcripts remain
the default, so cleanup is always an explicit choice. The built-in lists
are deliberately conservative (they avoid words that are also common
real terms); custom bounded JSON files can extend them.
"""
import json
import re
from pathlib import Path

MAX_FILE = 64 * 1024
MAX_ENTRIES = 100
MAX_ENTRY = 40
LANGUAGES = ("en", "es")
# Conservative defaults: only interjections that are rarely real content.
DEFAULT_FILLERS = {"en": ["um", "uh", "er", "hmm"], "es": ["eh"]}
# Orphaned punctuation left behind after removals.
SPACE_BEFORE_PUNCT = re.compile(r" +([,.!?;:])")
DOUBLED_PUNCT = re.compile(r"([,;:])\s*\1+")
LEADING_ORPHAN = re.compile(r"^[,;:.!?]\s*")
TRAILING_ORPHAN = re.compile(r"\s*[,;:]\s*$")


class Fillers:
    """Per-language filler lists compiled into word-boundary patterns."""

    def __init__(self, mapping):
        if not isinstance(mapping, dict) or not mapping:
            raise ValueError("Fillers must be a non-empty language map")
        self.patterns = {}
        total = 0
        for lang, words in mapping.items():
            if lang not in LANGUAGES:
                raise ValueError("Fillers support en/es lists only")
            if not isinstance(words, list) or len(words) > MAX_ENTRIES:
                raise ValueError("Each filler list must be an array of at most %d entries" % MAX_ENTRIES)
            cleaned = []
            seen = set()
            for word in words:
                if not isinstance(word, str) or not 1 <= len(word.strip()) <= MAX_ENTRY:
                    raise ValueError("Filler entries must be bounded non-empty strings")
                word = word.strip()
                if any(ord(c) < 32 for c in word):
                    raise ValueError("Filler entries cannot contain control characters")
                key = word.casefold()
                if key in seen:
                    continue
                seen.add(key)
                cleaned.append(word)
            total += len(cleaned)
            if cleaned:
                cleaned.sort(key=len, reverse=True)
                self.patterns[lang] = re.compile(
                    r"\b(?:" + "|".join(re.escape(w) for w in cleaned) + r")\b", re.IGNORECASE)
        if not total:
            raise ValueError("Filler lists need at least one entry")

    def strip(self, text, lang):
        """Remove fillers of one language and tidy the leftover spacing."""
        if not isinstance(text, str):
            raise ValueError("Invalid filler cleanup input")
        pattern = self.patterns.get(lang)
        if pattern is None:
            return text
        cleaned = pattern.sub("", text)
        cleaned = re.sub(r"\s+", " ", cleaned)
        cleaned = SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
        cleaned = DOUBLED_PUNCT.sub(r"\1", cleaned)
        cleaned = LEADING_ORPHAN.sub("", cleaned)
        cleaned = TRAILING_ORPHAN.sub("", cleaned)
        return cleaned.strip()


def load_fillers(value, base):
    """Load fillers from a profile value: ``true`` for defaults or a JSON path."""
    if value is True:
        return Fillers(DEFAULT_FILLERS)
    if isinstance(value, str) and value:
        resolved = (Path(base) / value).resolve()
        if not resolved.is_file() or resolved.stat().st_size > MAX_FILE:
            raise ValueError("Fillers file missing or oversized")
        return Fillers(json.loads(resolved.read_text(encoding="utf-8")))
    raise ValueError('Set "fillers" to true or to a JSON file path')
