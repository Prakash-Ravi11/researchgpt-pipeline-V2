"""Formatting-only matching with a character map into the untouched source.

No case folding, punctuation substitution, numeric repair or approximate search.
Line-break hyphens are removed only when the joined alphabetic word is also
attested unbroken in the declared source chunk. Ordinary compounds keep '-'.

Opt-in ``linebreak_hyphens="either"`` (quote matching linebreak_hyphen_v1):
a hyphen at a line break between letters ("chal-\nlenges") matches the quote
either joined ("challenges") or as a hyphenated compound ("self-attention"),
because PDF text cannot tell the two apart and single-use words are rarely
attested elsewhere in the same chunk. Everything else stays exact; the match
still maps back to the untouched source text.
"""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class QuoteMatch:
    start: int
    end: int
    text: str


class _Everything:
    def __contains__(self, item) -> bool:
        return True


def _normalize(text: str, attested):
    chars, spans = [], []
    i = 0
    while i < len(text):
        c = text[i]
        if c == "\u00ad":
            i += 1
            continue
        if c == "-":
            split = re.match(r"-[ \t]*\r?\n[ \t]*([A-Za-z]+)", text[i:])
            left = re.search(r"([A-Za-z]+)$", text[:i])
            if split and left:
                joined = left[1] + split[1]
                if joined not in attested:
                    chars.append("-")
                    spans.append((i, i + 1))
                i += split.start(1)
                continue
        if c.isspace():
            end = i + 1
            while end < len(text) and text[end].isspace():
                end += 1
            if chars and chars[-1] != " ":
                chars.append(" ")
                spans.append((i, end))
            i = end
            continue
        chars.append(c)
        spans.append((i, i + 1))
        i += 1
    if chars and chars[-1] == " ":
        chars.pop()
        spans.pop()
    return "".join(chars), spans


def resolve_quote(source: str, quote: str, *, linebreak_hyphens: str = "attested"
                  ) -> tuple[QuoteMatch | None, str | None]:
    """Return a unique source slice, or 'missing' / 'ambiguous'.

    linebreak_hyphens: "attested" (default, unchanged) or "either" (see module doc)."""
    if linebreak_hyphens == "attested":
        variants = [set(re.findall(r"\b[A-Za-z]+\b", source))]
    elif linebreak_hyphens == "either":
        variants = [_Everything(), set()]      # joined, then kept as "-"
    else:
        raise ValueError("unknown linebreak_hyphens mode")
    locations = set()
    for attested in variants:
        normalized, mapping = _normalize(source, attested)
        needle, _ = _normalize(quote, attested)
        if not needle:
            continue
        cursor = 0
        while (found := normalized.find(needle, cursor)) >= 0:
            locations.add((mapping[found][0], mapping[found + len(needle) - 1][1]))
            cursor = found + 1
    if len(locations) != 1:
        return None, "ambiguous" if locations else "missing"
    start, end = next(iter(locations))
    return QuoteMatch(start, end, source[start:end]), None
