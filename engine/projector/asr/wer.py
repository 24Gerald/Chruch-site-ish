"""Word error rate, with normalisation so "John 3:16" and "john three sixteen" compare equal."""

from __future__ import annotations

import re

_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_ORD = {"first": "1", "second": "2", "third": "3", "1st": "1", "2nd": "2", "3rd": "3"}


def _num_words_to_digits(tokens: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        val = None
        if t in _ONES:
            val = _ONES.index(t)
        elif t in _TENS[2:]:
            val = _TENS.index(t) * 10
            if i + 1 < len(tokens) and tokens[i + 1] in _ONES[1:10]:
                val += _ONES.index(tokens[i + 1])
                i += 1
        if val is not None and i + 1 < len(tokens) and tokens[i + 1] == "hundred":
            val *= 100
            i += 1
            if i + 1 < len(tokens) and tokens[i + 1] == "and":
                i += 1
            if i + 1 < len(tokens) and tokens[i + 1] in _ONES[1:]:
                val += _ONES.index(tokens[i + 1])
                i += 1
            elif i + 1 < len(tokens) and tokens[i + 1] in _TENS[2:]:
                val += _TENS.index(tokens[i + 1]) * 10
                i += 1
                if i + 1 < len(tokens) and tokens[i + 1] in _ONES[1:10]:
                    val += _ONES.index(tokens[i + 1])
                    i += 1
        out.append(str(val) if val is not None else _ORD.get(t, t))
        i += 1
    return out


def normalize_for_wer(text: str) -> list[str]:
    text = text.lower().replace("’", "'")
    text = re.sub(r"(\d+):(\d+)", r"\1 \2", text)
    text = re.sub(r"(\d+)-(\d+)", r"\1 \2", text)
    text = re.sub(r"[^a-z0-9' ]+", " ", text)
    return _num_words_to_digits(text.split())


def edit_distance(a: list[str], b: list[str]) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, y in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y))
        prev = cur
    return prev[-1]


def wer(reference: str, hypothesis: str) -> tuple[float, int, int]:
    """(WER, errors, reference words)."""
    r, h = normalize_for_wer(reference), normalize_for_wer(hypothesis)
    errs = edit_distance(r, h)
    return (errs / len(r) if r else float(bool(h))), errs, len(r)
