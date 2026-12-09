"""Text normalisation and the pattern language of the knowledge base.

A pattern is one or more words. A word ending with "*" matches by prefix. Between two words of a
pattern up to two other words may stand. Prefix matching instead of a morphology library keeps the
core dependency-free and works for Russian and Kyrgyz word forms alike.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

_WORD = "0-9a-zа-яңөү"
_NOT_WORD = re.compile(f"[^{_WORD}]+")
_TAG = re.compile(r"<[^>]+>")
_GAP = f"(?: [{_WORD}]+){{0,2}} "


def strip_html(raw: str) -> str:
    return html.unescape(_TAG.sub(" ", raw or "")).strip()


def normalize(raw: str) -> str:
    """Lowercase, "ё" -> "е", everything that is not a letter or a digit becomes one space."""
    text = strip_html(raw).lower().replace("ё", "е")
    return _NOT_WORD.sub(" ", text).strip()


@dataclass(frozen=True)
class Hit:
    start: int
    end: int
    text: str
    pattern: str


class Lexicon:
    """A named list of compiled patterns."""

    def __init__(self, patterns: list[str] | None):
        self.patterns: list[tuple[str, re.Pattern[str]]] = [(p, _compile(p)) for p in (patterns or [])]

    def __bool__(self) -> bool:
        return bool(self.patterns)

    def find(self, text: str) -> list[Hit]:
        hits = []
        for source, rx in self.patterns:
            for m in rx.finditer(text):
                hits.append(Hit(m.start(), m.end(), m.group(0), source))
        return hits

    def any(self, text: str) -> bool:
        return any(rx.search(text) for _, rx in self.patterns)


def _compile(pattern: str) -> re.Pattern[str]:
    words = str(pattern).lower().replace("ё", "е").replace("-", " ").split()
    parts = []
    for word in words:
        if word.endswith("*"):
            parts.append(re.escape(word[:-1]) + f"[{_WORD}]*")
        else:
            parts.append(re.escape(word))
    return re.compile(f"(?<![{_WORD}])" + _GAP.join(parts) + f"(?![{_WORD}])")


def negated(text: str, start: int, negations: frozenset[str]) -> bool:
    """True when one of the two words right before `start` is a negation ("не закрыт", "не был закрыт")."""
    before = text[:start].split()[-2:]
    return any(word in negations for word in before)


def pending(text: str, start: int, words: frozenset[str]) -> bool:
    """True when the phrase before `start` only asks when it will happen ("когда отменят лимиты")."""
    return any(word in words for word in text[:start].split()[-6:])


def overlaps(hit: Hit, others: list[Hit]) -> bool:
    return any(hit.start < o.end and o.start < hit.end for o in others)


def round_half_away(value: float) -> int:
    """-1.5 -> -2, 2.5 -> 3: a half always rounds to the stronger score."""
    return int(abs(value) + 0.5) * (1 if value >= 0 else -1)
