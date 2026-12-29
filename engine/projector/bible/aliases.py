"""Spoken and written names for books and translations.

The reference parser (Phase 3) works on lower-case word tokens from the speech
recogniser. ``match_book(tokens, i)`` finds the longest book name starting at
token ``i``, so "first john" wins over "john" and "song of solomon" over "song".

Names cover: official names, abbreviations, ordinal forms for numbered books
("first", "1st", "one", "i", "1"), "the book of ...", "the gospel of/according to ...",
and spellings speech recognisers commonly produce (e.g. "phillipians", "revelations").
Add new mishearings to ``_EXTRA`` as the corpus finds them.
"""

from __future__ import annotations

import re
from functools import lru_cache

from projector.bible.books import BOOKS

# Base names per book (without the leading number for numbered books).
_BASE: dict[str, list[str]] = {
    "GEN": ["genesis", "gen"],
    "EXO": ["exodus", "exod", "exo", "ex"],
    "LEV": ["leviticus", "lev"],
    "NUM": ["numbers", "num"],
    "DEU": ["deuteronomy", "deut", "deu", "dueteronomy", "deutronomy", "deuteronomi"],
    "JOS": ["joshua", "josh"],
    "JDG": ["judges", "judg"],
    "RUT": ["ruth"],
    "SA": ["samuel", "sam"],
    "KI": ["kings", "kgs"],
    "CH": ["chronicles", "chron", "chr"],
    "EZR": ["ezra"],
    "NEH": ["nehemiah", "neh", "nehemia"],
    "EST": ["esther", "esth", "ester"],
    "JOB": ["job"],
    "PSA": ["psalms", "psalm", "psa", "ps", "psalter", "salm", "salms", "sams"],
    "PRO": ["proverbs", "proverb", "prov"],
    "ECC": ["ecclesiastes", "eccl", "eccles", "ecc", "ecclesiastics", "ecclesiasties", "qoheleth"],
    "SNG": ["song of songs", "song of solomon", "songs of solomon", "song of song", "songs", "canticles", "sos"],
    "ISA": ["isaiah", "isa", "isaia", "esaias"],
    "JER": ["jeremiah", "jer", "jeremaiah", "jeremia"],
    "LAM": ["lamentations", "lam", "lamentation"],
    "EZK": ["ezekiel", "ezek", "eze", "ezekial"],
    "DAN": ["daniel", "dan"],
    "HOS": ["hosea", "hos", "hosia"],
    "JOL": ["joel"],
    "AMO": ["amos"],
    "OBA": ["obadiah", "obad", "obadaiah", "obadia"],
    "JON": ["jonah", "jona"],
    "MIC": ["micah", "mic", "mica"],
    "NAM": ["nahum", "nah"],
    "HAB": ["habakkuk", "hab", "habakuk", "habbakuk", "habakook"],
    "ZEP": ["zephaniah", "zeph", "zephania"],
    "HAG": ["haggai", "hag", "hagai"],
    "ZEC": ["zechariah", "zech", "zec", "zachariah", "zecharia", "zacharias"],
    "MAL": ["malachi", "mal", "malachai"],
    "MAT": ["matthew", "matt", "mat", "mathew"],
    "MRK": ["mark", "mrk", "mk", "marc"],
    "LUK": ["luke", "luk", "lk"],
    "JHN": ["john", "jhn", "jn"],
    "ACT": ["acts", "acts of the apostles", "act"],
    "ROM": ["romans", "rom", "roman"],
    "CO": ["corinthians", "cor", "corinthian", "corinthian's"],
    "GAL": ["galatians", "gal", "galatian", "galations"],
    "EPH": ["ephesians", "eph", "ephesian", "ephesions"],
    "PHP": ["philippians", "phil", "php", "phillipians", "philipians", "phillippians", "philippian"],
    "COL": ["colossians", "col", "colosians", "collosians", "colossian"],
    "TH": ["thessalonians", "thess", "thes", "thessalonian", "thesalonians"],
    "TI": ["timothy", "tim", "timoty"],
    "TIT": ["titus", "tit"],
    "PHM": ["philemon", "phlm", "phm", "philemone"],
    "HEB": ["hebrews", "heb", "hebrew"],
    "JAS": ["james", "jas", "jam"],
    "PE": ["peter", "pet", "pt"],
    "JN": ["john", "jn", "jhn"],
    "JUD": ["jude"],
    "REV": ["revelation", "revelations", "rev", "the revelation", "revelation of john", "apocalypse"],
}

# Numbered books: base key -> {number: code}
_NUMBERED = {
    "SA": {1: "1SA", 2: "2SA"},
    "KI": {1: "1KI", 2: "2KI"},
    "CH": {1: "1CH", 2: "2CH"},
    "CO": {1: "1CO", 2: "2CO"},
    "TH": {1: "1TH", 2: "2TH"},
    "TI": {1: "1TI", 2: "2TI"},
    "PE": {1: "1PE", 2: "2PE"},
    "JN": {1: "1JN", 2: "2JN", 3: "3JN"},
}
_ORDINALS = {
    1: ["1", "1st", "first", "one", "i"],
    2: ["2", "2nd", "second", "two", "ii"],
    3: ["3", "3rd", "third", "three", "iii"],
}
# Names that only make sense with "the"/"book of" in front, or extra mishearings.
_EXTRA: dict[str, list[str]] = {
    "1SA": ["first book of samuel"],
    "2SA": ["second book of samuel"],
    "1KI": ["first book of kings"],
    "2KI": ["second book of kings"],
    "JHN": ["saint john", "st john"],
    "MAT": ["saint matthew", "st matthew"],
    "MRK": ["saint mark", "st mark"],
    "LUK": ["saint luke", "st luke"],
}
# Words a preacher puts in front of a book name that we can skip.
_LEAD_INS = ["the book of", "book of", "the gospel of", "the gospel according to", "gospel of", "gospel according to", "the epistle to the", "the letter to the", "epistle to the", "letter to the", "the"]


def normalize(text: str) -> str:
    """Lower-case, drop punctuation except digits/letters/apostrophes, collapse spaces."""
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9' ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def tokenize(text: str) -> list[str]:
    return normalize(text).split()


@lru_cache(maxsize=1)
def book_aliases() -> dict[str, str]:
    """Every known name (normalized) -> USFM code."""
    out: dict[str, str] = {}

    def add(name: str, code: str) -> None:
        n = normalize(name)
        if n and n not in out:
            out[n] = code

    for b in BOOKS:  # official names and codes first
        add(b.name, b.code)
        add(b.code, b.code)
    for key, names in _BASE.items():
        if key in _NUMBERED:
            for num, code in _NUMBERED[key].items():
                for ordinal in _ORDINALS[num]:
                    for nm in names:
                        add(f"{ordinal} {nm}", code)
        else:
            for nm in names:
                add(nm, key)
    for code, names in _EXTRA.items():
        for nm in names:
            add(nm, code)
    # Lead-ins: "the book of romans", "the gospel of john", "the letter to the hebrews"
    for name, code in list(out.items()):
        for lead in _LEAD_INS:
            add(f"{lead} {name}", code)
    return out


@lru_cache(maxsize=1)
def _max_alias_tokens() -> int:
    return max(len(a.split()) for a in book_aliases())


# Single-token aliases that are also everyday English words; only accept them
# when a number follows (checked by the caller via ``needs_number``).
AMBIGUOUS_WORDS = {
    "job", "mark", "acts", "act", "numbers", "num", "songs", "ruth", "amos", "james", "jude",
    "john", "luke", "roman", "hebrew", "lam", "dan", "gen", "ex", "col", "phil", "tim", "pet",
    "mic", "jam", "sam", "rev", "mica", "jona", "ester",
}


def match_book(tokens: list[str], i: int = 0) -> tuple[str, int] | None:
    """Longest book name starting at ``tokens[i]``. Returns (code, tokens used) or None."""
    aliases = book_aliases()
    for n in range(min(_max_alias_tokens(), len(tokens) - i), 0, -1):
        cand = " ".join(tokens[i : i + n])
        code = aliases.get(cand)
        if code:
            return code, n
    return None


def resolve_book(name: str) -> str | None:
    """Whole-string lookup: "1st Corinthians" -> "1CO"."""
    return book_aliases().get(normalize(name))


# ---------------------------------------------------------------- translations
# Spoken names -> translation code. Includes translations we can't ship yet, so
# "read it in the NIV" is still understood (and we can fall back and tell the operator).
_TRANSLATIONS: dict[str, list[str]] = {
    "KJV": ["kjv", "k j v", "king james", "king james version", "authorised version", "authorized version", "the king james", "kj"],
    "NKJV": ["nkjv", "n k j v", "new king james", "new king james version"],
    "NLT": ["nlt", "n l t", "new living", "new living translation"],
    "NIV": ["niv", "n i v", "new international", "new international version"],
    "TPT": ["tpt", "t p t", "passion", "the passion", "passion translation", "the passion translation"],
    "MSB": ["msb", "m s b", "majority standard", "majority standard bible"],
    "BSB": ["bsb", "b s b", "berean", "berean standard", "berean standard bible", "berean study bible"],
    "WEB": ["web", "w e b", "world english", "world english bible"],
    "ASV": ["asv", "a s v", "american standard", "american standard version"],
    "ESV": ["esv", "e s v", "english standard", "english standard version"],
    "NASB": ["nasb", "n a s b", "new american standard"],
    "AMP": ["amp", "amplified", "the amplified", "amplified bible", "amplified version"],
    "MSG": ["msg", "the message", "message bible", "message translation"],
}


@lru_cache(maxsize=1)
def translation_aliases() -> dict[str, str]:
    return {normalize(a): code for code, names in _TRANSLATIONS.items() for a in names}


def match_translation(tokens: list[str], i: int = 0) -> tuple[str, int] | None:
    aliases = translation_aliases()
    longest = max(len(a.split()) for a in aliases)
    for n in range(min(longest, len(tokens) - i), 0, -1):
        code = aliases.get(" ".join(tokens[i : i + n]))
        if code:
            return code, n
    return None
