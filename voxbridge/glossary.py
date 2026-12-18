"""Deterministic glossary protection for local phrase translation.

Terms are masked with distinctive placeholders before translation and
restored afterwards. Restoration is verified: if the translation model
loses or corrupts a placeholder, the phrase fails closed instead of
silently emitting glossary markers or losing the mandated term.
"""
import json
import re
from pathlib import Path

MAX_FILE = 64 * 1024
MAX_ENTRIES = 500
MAX_TERM = 120
PAIRS = ("en-es", "es-en")
PLACEHOLDER = re.compile(r"GLTERM\s*(\d+)", re.IGNORECASE)


class Glossary:
    """Term map for one translation direction, longest term wins."""

    def __init__(self, mapping):
        if not isinstance(mapping, dict) or not mapping:
            raise ValueError("Glossary direction must contain a non-empty term map")
        if len(mapping) > MAX_ENTRIES:
            raise ValueError("Glossary exceeds the entry limit")
        normalized = []
        for term, target in mapping.items():
            for value in (term, target):
                if not isinstance(value, str) or not value.strip() or len(value) > MAX_TERM:
                    raise ValueError("Glossary terms and translations must be bounded non-empty strings")
                if "\x00" in value or any(ord(c) < 32 for c in value):
                    raise ValueError("Glossary terms cannot contain control characters")
                if PLACEHOLDER.search(value):
                    raise ValueError("Glossary values cannot contain glossary placeholders")
            normalized.append((term.strip(), target.strip()))
        normalized.sort(key=lambda pair: len(pair[0]), reverse=True)
        self.entries = normalized
        self.pattern = re.compile(
            r"\b(" + "|".join(re.escape(term) for term, _ in normalized) + r")\b", re.IGNORECASE)

    def apply(self, text):
        """Mask glossary terms; returns (masked text, target list) or (text, None)."""
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Invalid glossary input")
        if PLACEHOLDER.search(text):
            raise ValueError("Input contains a reserved glossary placeholder")
        targets = []

        def mask(match):
            term = match.group(1)
            target = next(t for source, t in self.entries if source.casefold() == term.casefold())
            targets.append(target)
            return f"GLTERM{len(targets) - 1}"

        masked = self.pattern.sub(mask, text)
        return (masked, targets) if targets else (text, None)

    def restore(self, text, targets):
        """Restore mandated translations; fails closed on corruption or leftovers."""
        if not isinstance(text, str) or targets is None:
            raise ValueError("Invalid glossary restoration input")

        def replace(match):
            index = int(match.group(1))
            if index >= len(targets):
                raise ValueError("Translation lost or invented a glossary placeholder")
            return targets[index]

        restored = PLACEHOLDER.sub(replace, text)
        if PLACEHOLDER.search(restored):
            raise ValueError("Glossary placeholder survived restoration")
        return restored


def load_glossaries(path, base):
    """Load per-direction glossaries from one bounded JSON file."""
    resolved = (Path(base) / str(path)).resolve()
    if not resolved.is_file() or resolved.stat().st_size > MAX_FILE:
        raise ValueError("Glossary file missing or oversized")
    data = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Glossary must be an object")
    glossaries = {}
    for pair in PAIRS:
        if pair in data:
            glossaries[pair] = Glossary(data[pair])
    unknown = set(data) - set(PAIRS)
    if unknown:
        raise ValueError("Unsupported glossary direction: " + ", ".join(sorted(unknown)))
    return glossaries