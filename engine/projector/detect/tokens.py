"""Tokens for the reference parser.

Text from the recogniser is turned into a flat token list:

* ``word``  - lower-case word ("romans", "verse", "twenty")
* ``num``   - digits ("3", "16")
* ``colon`` - ":" or "." between numbers ("3:16", "3.16")
* ``dash``  - "-" or "–" between numbers ("3-16", "4-7")
* ``end``   - sentence end (". ? ! ;" not between digits)

Commas and other punctuation are dropped ("Romans 8, verse 28" == "Romans 8 verse 28").
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_TOKEN = re.compile(
    r"(?P<num>\d+)|(?P<sep>(?<=\d)\s*[:.]\s*(?=\d)|(?<=\d)\s*[-–—]\s*(?=\d))|(?P<word>[a-z]+(?:'[a-z]+)?)|(?P<end>[.?!;]+)",
)


@dataclass(frozen=True)
class Token:
    kind: str  # word | num | colon | dash | end
    text: str

    @property
    def value(self) -> int:
        return int(self.text)


def tokenize(text: str) -> list[Token]:
    out: list[Token] = []
    for m in _TOKEN.finditer(text.lower().replace("’", "'")):
        if m.group("num"):
            out.append(Token("num", m.group("num")))
        elif m.group("sep"):
            out.append(Token("colon" if m.group("sep").strip() in ":." else "dash", m.group("sep").strip()))
        elif m.group("word"):
            out.append(Token("word", m.group("word")))
        else:
            out.append(Token("end", m.group("end")))
    return out


# ------------------------------------------------------------------ number words
_ONES = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_ONES["oh"] = 0
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}
_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9,
    "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15, "sixteenth": 16,
    "seventeenth": 17, "eighteenth": 18, "nineteenth": 19, "twentieth": 20,
}


def parse_number(toks: list[Token], i: int, ordinals: bool = False) -> tuple[int, int] | None:
    """Read a number at ``toks[i]``: digits, or words up to 999 ("one hundred and nineteen").

    Returns (value, index after it) or None.
    """
    if i >= len(toks):
        return None
    t = toks[i]
    if t.kind == "num":
        return t.value, i + 1
    if t.kind != "word":
        return None
    if ordinals and t.text in _ORDINALS:
        return _ORDINALS[t.text], i + 1

    def small(j: int) -> tuple[int, int] | None:  # 1..99
        if j >= len(toks) or toks[j].kind != "word":
            return None
        w = toks[j].text
        if w in _TENS:
            v = _TENS[w]
            if j + 1 < len(toks) and toks[j + 1].kind == "word" and toks[j + 1].text in _ONES and 0 < _ONES[toks[j + 1].text] < 10:
                return v + _ONES[toks[j + 1].text], j + 2
            return v, j + 1
        if w in _ONES and w != "oh":
            return _ONES[w], j + 1
        return None

    if t.text in ("a", "one") and i + 1 < len(toks) and toks[i + 1].text == "hundred":
        hundreds, j = 1, i + 1
    else:
        first = small(i)
        if not first:
            return None
        v, j = first
        # digit by digit: "one oh five" = 105
        if v < 10 and j + 1 < len(toks) and toks[j].text in ("oh", "zero") and toks[j + 1].kind == "word" and toks[j + 1].text in _ONES and _ONES[toks[j + 1].text] < 10:
            return v * 100 + _ONES[toks[j + 1].text], j + 2
        if not (j < len(toks) and toks[j].text == "hundred" and v < 10):
            return v, j
        hundreds = v
    j += 1  # past "hundred"
    total = hundreds * 100
    k = j + 1 if j < len(toks) and toks[j].text == "and" else j
    rest = small(k)
    if rest:
        return total + rest[0], rest[1]
    return total, j
