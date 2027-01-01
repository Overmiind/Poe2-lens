"""Name normalization and parsing of OCR lines.

Typical OCR artefacts on the PoE2 font:
* "1x" -> "lx", "Ix", "ix", "|x", "1×", "1X", "1 x";
* "0" <-> "O"/"o"/"D", "5" <-> "S", "8" <-> "B", "2" <-> "Z";
* stray frame characters "|", "[", "»", double spaces, apostrophes ’ ` ´;
* glued "14xExalted Orb" or split "Exal ted".
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from rapidfuzz import fuzz

_DIGIT_FIX = str.maketrans({"l": "1", "I": "1", "i": "1", "|": "1", "!": "1", "L": "1", "]": "1", "[": "1",
                            "O": "0", "o": "0", "D": "0", "Q": "0",
                            "S": "5", "s": "5", "B": "8", "Z": "2", "z": "2", "g": "9", "G": "6", "T": "7"})

_APOSTROPHES = str.maketrans({"’": "'", "`": "'", "´": "'", "‘": "'"})

# "14x", "lx", "1 x", "14×", "x14" (OCR sometimes puts the x after the number with a space)
_COUNT_PREFIX = re.compile(r"^\s*([0-9lIi|!LOoDQSBZzgGT\]\[]{1,4})\s*[xX×хХ*]\s*(?=\S)")
_COUNT_SUFFIX = re.compile(r"\s+[xX×хХ*]\s*([0-9lIiOoSBZ]{1,4})\s*$")
# "(LEVEL20)": OCR loses the space as well, and then the word must be followed by a real digit
_LEVEL = re.compile(r"\(?\s*\b(?:level|lvl|lv)(?:\b\.?\s*:?\s*|(?=[0-9]))([0-9lIiOoSBZ]{1,3})\b\s*\)?", re.IGNORECASE)
_STACK = re.compile(r"s\s*[tl]\s*a\s*c\s*k\W*s\s*[i1l|]\s*z\s*e\s*[:;.]?\s*([0-9lIiOoSBZ,.\s]{1,9})\s*/\s*([0-9lIiOoSBZ,.\s]{1,9})", re.IGNORECASE)
_JUNK = re.compile(r"[^\w\s'\-:(),]")
_CJK = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")
_SPACES = re.compile(r"\s+")


def fix_digits(token: str) -> int | None:
    digits = token.translate(_DIGIT_FIX)
    digits = re.sub(r"[^0-9]", "", digits)
    return int(digits) if digits else None


def normalize_name(name: str) -> str:
    """Search key: lower case, without diacritics, junk and extra spaces. The level and the count must already be cut
    out."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    s = s.translate(_APOSTROPHES)
    s = _JUNK.sub(" ", s)
    s = s.replace("(", " ").replace(")", " ")
    s = _SPACES.sub(" ", s).strip().lower()
    return s


@dataclass(slots=True)
class ParsedLine:
    name: str
    count: int = 1
    level: int | None = None
    raw: str = ""
    count_read: bool = False       # the line had "Nx"/"xN"; otherwise count=1 is a guess


def parse_item_line(text: str) -> ParsedLine | None:
    """«14x Exalted Orb» / «lx Divine Orb» / «Uncut Skill Gem (Level 16)» / «Chaos Orb x3»."""
    raw = text
    # RapidOCR sometimes reads the edge of the plate as a CJK character: "华1x Perfect Orb"
    t = _CJK.sub("", text).translate(_APOSTROPHES).strip(" |[]{}»«•·-—:;.,")
    if not t:
        return None
    count, count_read = 1, False
    m = _COUNT_PREFIX.match(t)
    # "Box Orb" must not become 80 pieces: a token without digits is accepted only as a single "l/I/i/|"
    if m and not any(ch.isdigit() for ch in m.group(1)) and m.group(1) not in ("l", "I", "i", "|", "!"):
        m = None
    if m:
        c = fix_digits(m.group(1))
        if c:
            count, count_read = c, True
            t = t[m.end():]
    else:
        m = _COUNT_SUFFIX.search(t)
        if m:
            c = fix_digits(m.group(1))
            if c:
                count, count_read = c, True
                t = t[:m.start()]
    level = None
    m = _LEVEL.search(t)
    if m:
        level = fix_digits(m.group(1))
        t = (t[:m.start()] + t[m.end():]).strip()
    t = t.strip(" |[]{}»«•·-—:;.,")
    if len(re.sub(r"[^A-Za-z]", "", t)) < 3:
        return None
    return ParsedLine(name=_SPACES.sub(" ", t).strip(), count=count, level=level, raw=raw, count_read=count_read)


def lost_count(raw: str, name: str) -> bool:
    """The line had "8x", but OCR could not read the digit: "BXEXCEPTIONALVERISIUM", "X Vaal Orb"."""
    r, n = (re.sub(r"[^a-z0-9]", "", s.lower()) for s in (raw, name))
    extra = len(r) - len(n)
    return 1 <= extra <= 5 and "x" in r[:extra + 1] and fuzz.ratio(r[extra:], n) > fuzz.ratio(r, n)


def parse_stack_size(text: str) -> tuple[int, int] | None:
    m = _STACK.search(text)
    if not m:
        return None
    a, b = fix_digits(m.group(1)), fix_digits(m.group(2))
    if a is None or b is None:
        return None
    return a, b


def parse_level(text: str) -> int | None:
    m = _LEVEL.search(text)
    return fix_digits(m.group(1)) if m else None


def parse_amount(text: str) -> int | None:
    """"1,234,567" / "42.4k" / "1.2M" -> int (gold, experience)."""
    t = text.strip().lower().replace(" ", "")
    m = re.search(r"([0-9lIiOoSBZ][0-9lIiOoSBZ,.]*)\s*([km]?)", t)
    if not m:
        return None
    num, suf = m.group(1), m.group(2)
    num = num.translate(_DIGIT_FIX)
    if suf:
        try:
            return int(float(num.replace(",", ".")) * (1000 if suf == "k" else 1_000_000))
        except ValueError:
            return None
    digits = re.sub(r"[^0-9]", "", num)
    return int(digits) if digits else None
