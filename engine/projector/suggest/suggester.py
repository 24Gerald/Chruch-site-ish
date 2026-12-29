"""Suggest scripture the preacher alludes to without naming it.

Every few seconds the last ~40 words of the sermon are compared with every verse and
short passage, by meaning (``VerseVectors``) and by shared rare words (``Lexical``). A
strong enough match becomes a ``suggestion`` event for the operator's suggestions panel.
Suggestions are **never** projected automatically.

* Nothing is suggested from small talk ("please turn off your phones"): the match must
  clear ``threshold``.
* The same passage isn't suggested twice within a few minutes, nor anything that was just
  called by name (``note_shown``).
* A verse being read aloud word for word (e.g. from a translation we don't have) is flagged
  ``meta["reading"]``.
"""

from __future__ import annotations

import time

from projector.bible.refs import Ref, overlaps
from projector.events import DetectedEvent, TranscriptSegment
from projector.suggest.lexical import Lexical, content_words

WINDOW_WORDS = 40
QUERY_MIN_WORDS = 15  # top up the newest words with older ones only to reach this many
MIN_NEW_WORDS = 6
MAX_NEW_WORDS = 20  # without a sentence end, check anyway after this many words
REPEAT_S = 300.0


def near(a: str, b: str, verses: int = 3) -> bool:
    """Same passage, or within a few verses of it in the same chapter (one story, not two suggestions)."""
    if overlaps(a, b):
        return True
    try:
        ra, rb = Ref.parse(a), Ref.parse(b)
    except (ValueError, KeyError):
        return False
    if (ra.book, ra.chapter) != (rb.book, rb.chapter) or ra.verse is None or rb.verse is None:
        return False
    a1, a2 = ra.verse, ra.end_verse or ra.verse
    b1, b2 = rb.verse, rb.end_verse or rb.verse
    return min(abs(a1 - b2), abs(b1 - a2)) <= verses


class Suggester:
    def __init__(self, store, vectors=None, embedder=None, lexical: Lexical | None = None, threshold: float | None = None,
                 min_interval_s: float = 2.5, max_suggestions: int = 2, translations: tuple[str, ...] = ("BSB", "KJV", "WEB")) -> None:
        self.store = store
        self.vectors = vectors
        self.embedder = embedder
        self.lexical = lexical or Lexical(store, [t for t in translations if store.has(t)])
        # Measured on the sample sermons: allusions score >= ~0.95 with the meaning index,
        # announcements and small talk <= ~0.90. Word overlap alone needs a stricter bar.
        self.threshold = threshold if threshold is not None else (0.95 if vectors is not None else 0.85)
        self.min_interval_s = min_interval_s
        from projector.detect.parser import Parser

        self._parser = Parser(lambda b, c: store.chapter_length(b, c) if store.translations else 0)
        self.max_suggestions = max_suggestions
        self.reset()

    def reset(self) -> None:
        self.words: list[str] = []
        self.new_words = 0
        self.last_t = -1e9
        self.recent: list[tuple[str, float]] = []
        self.last_query_ms = 0.0

    def note_shown(self, ref: str, t: float) -> None:
        """A reference that was called by name or put on screen: don't suggest it again."""
        self.recent.append((ref, t))

    # ------------------------------------------------------------ input
    def feed(self, segment: TranscriptSegment) -> list[DetectedEvent]:
        t = segment.available_at if segment.available_at is not None else segment.t1
        return self.update(segment.text, "final" if segment.final else "partial", t, segment.end_of_speech)

    def update(self, text: str, kind: str, t: float, end_of_speech: bool = False) -> list[DetectedEvent]:
        if kind != "final":
            return []
        ws = text.split()
        self.words.extend(ws)
        self.words = self.words[-WINDOW_WORDS * 3 :]
        self.new_words += len(ws)
        sentence_end = text.rstrip().endswith((".", "?", "!")) or end_of_speech
        # Check at the end of a sentence (half a thought matches badly), or after a long run of words.
        if self.new_words < MIN_NEW_WORDS or not (sentence_end or self.new_words >= MAX_NEW_WORDS) or t - self.last_t < self.min_interval_s:
            return []
        # Focus on what was said since the last check (plus a little context), so a strong match
        # from the previous sentence doesn't drown out a new allusion.
        n = min(WINDOW_WORDS, max(self.new_words, QUERY_MIN_WORDS))
        self.new_words, self.last_t = 0, t
        return self._suggest(" ".join(self.words[-n:]), t)

    # ------------------------------------------------------------ scoring
    def candidates(self, query: str) -> list[tuple[str, float, float, float]]:
        """(ref, combined score, meaning similarity, word overlap) best first."""
        if len(content_words(query)) < 4:
            return []
        t0 = time.perf_counter()
        cand: dict[str, tuple[float, list[tuple[str, int, int]]]] = {}
        q = None
        if self.vectors is not None and self.embedder is not None:
            q = self.embedder.query(query)
            for ref, sim, span in self.vectors.search(q, 30):
                cand[ref] = (sim, [self.vectors.refs[i] for i in range(span[0], span[1] + 1)])
        for key, _ in self.lexical.search(query, 10):
            ref = f"{key[0]}.{key[1]}.{key[2]}"
            if ref not in cand:
                # found by shared words: still judged by its real meaning score when we have one
                cand[ref] = (self.vectors.similarity(q, [key]) if q is not None else 0.0, [key])
        out = []
        for ref, (sim, keys) in cand.items():
            lex = max(self.lexical.score(query, k) for k in keys) / len(keys) ** 0.5
            lex_n = lex / (lex + 12.0)
            combined = (sim + 0.35 * lex_n) if q is not None else (0.45 + 0.6 * lex_n)
            out.append((ref, combined, sim, lex_n))
        self.last_query_ms = (time.perf_counter() - t0) * 1000
        return sorted(out, key=lambda x: -x[1])

    def _names_a_verse(self, query: str) -> bool:
        """Words that call a verse by name ("Psalm twenty three verse one") are the parser's job."""
        from projector.detect.parser import Candidate, Context
        from projector.detect.tokens import tokenize

        return any(isinstance(c, Candidate) and c.confidence >= 0.6 for c in self._parser.parse(tokenize(query), Context()))

    def _suggest(self, query: str, t: float) -> list[DetectedEvent]:
        self.recent = [(r, tt) for r, tt in self.recent if t - tt < REPEAT_S]
        if self._names_a_verse(query):
            return []
        events: list[DetectedEvent] = []
        best = None
        for ref, score, sim, lex in self.candidates(query):
            if score < self.threshold or len(events) >= self.max_suggestions:
                break
            if best is not None and score < best - 0.02:
                break  # a second suggestion only when it nearly ties with the first
            if any(near(ref, r) for r, _ in self.recent) or any(near(ref, e.ref) for e in events):
                continue  # the same passage (or one next to it) was suggested or shown recently
            r = Ref.parse(ref)
            keys = [(r.book, r.chapter, v) for v in range(r.verse or 1, (r.end_verse or r.verse or 1) + 1)]
            reading = max(self.lexical.read_fraction(query, k) for k in keys) >= 0.7 and len(content_words(query)) >= 6
            # 0.5 at the threshold, rising to 0.95 about 0.3 above it (scores reach ~1.25 for near-quotes)
            conf = round(min(0.95, 0.5 + 1.5 * (score - self.threshold)), 3)
            best = score if best is None else best
            events.append(DetectedEvent(t=t, type="suggestion", ref=ref, mode="suggest", confidence=conf,
                                        meta={"score": round(score, 3), "meaning": round(sim, 3), "words": round(lex, 3), "reading": reading, "heard": query[-120:]}))
            self.recent.append((ref, t))
        return events
