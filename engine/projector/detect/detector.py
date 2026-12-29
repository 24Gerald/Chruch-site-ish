"""Streaming reference detection with chapter context, debouncing and auto/queue decisions.

Input: transcript updates (settled ``final`` text plus the current ``partial`` guess).
Output: ``DetectedEvent`` objects to show (``auto``) or offer to the operator (``queue``).

When is a reference ready?
    The recogniser delivers text a few words at a time, so "John 3" may still become
    "John 3:16-18". A reference is acted on when it is *closed*: a word follows that
    can't continue it (not "verse", "to", a number...), a sentence ends with more
    words after it, or the speaker stops. (A full stop at the very end of the text
    doesn't count: Whisper puts one at the end of every guess.) A reference with a verse in the partial text that is unchanged in
    two consecutive updates is also acted on, so we don't wait for the next word.

Corrections:
    If a reference was acted on from partial text and the settled text says something
    different, or adds to it ("John 3:16" -> "John 3:16-18", or a translation is named
    right after), an update is emitted with ``meta["replaces"]`` = the old reference.
    References from settled text are never revised.

Auto vs queue:
    ``auto`` needs confidence >= ``auto_threshold`` and a verse (not a whole chapter).
    Everything else above ``min_confidence`` is queued for the operator.
"""

from __future__ import annotations

from dataclasses import dataclass

from projector.bible.refs import Ref
from projector.detect.parser import AUTO_THRESHOLD, Candidate, Context, Parser, TranslationMention
from projector.detect.tokens import Token, tokenize
from projector.events import DetectedEvent, TranscriptSegment

# Tokens that mean a reference may still be growing.
_PENDING_WORDS = {
    "verse", "verses", "v", "vs", "chapter", "to", "through", "thru", "till", "until", "and", "of",
    "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "oh",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "the", "that", "same",
    "from", "colon",
}
_WINDOW_TOKENS = 120
_TRANSLATION_ATTACH_S = 15.0
_DUPLICATE_S = 10.0


@dataclass
class _Emitted:
    ref: str
    translation: str | None
    from_final: bool
    t: float
    end: int = -1  # absolute token index after the reference


def chapter_len_from_store():
    """Verse counts from the installed Bible packs (KJV numbering), or None if none are installed."""
    try:
        from projector.bible.store import BibleStore

        store = BibleStore.load_default()
    except Exception:
        return None
    if not store.translations:
        return None
    return lambda b, c: store.chapter_length(b, c)


class ReferenceDetector:
    def __init__(
        self,
        chapter_len=None,
        auto_threshold: float = AUTO_THRESHOLD,
        min_confidence: float = 0.4,
        context_ttl_s: float = 600.0,
        load_bible: bool = True,
    ) -> None:
        if chapter_len is None and load_bible:
            chapter_len = chapter_len_from_store()
        self.parser = Parser(chapter_len, context_ttl_s)
        self.auto_threshold = auto_threshold
        self.min_confidence = min_confidence
        self.reset()

    def reset(self) -> None:
        self.ctx = Context()
        self.final: list[Token] = []
        self.partial: list[Token] = []
        self.base = 0  # absolute index of self.final[0]
        self.emitted: dict[int, _Emitted] = {}
        self.prev_partial: set[tuple[int, str]] = set()
        self.last_event: DetectedEvent | None = None
        self.ctx_key = -1  # token position of the reference that set the current context

    # ------------------------------------------------------------ input
    def feed(self, segment: TranscriptSegment) -> list[DetectedEvent]:
        """Benchmark interface: one transcript segment (final or partial)."""
        t = segment.available_at if segment.available_at is not None else segment.t1
        return self.update(segment.text, "final" if segment.final else "partial", t, end_of_speech=segment.end_of_speech)

    def update(self, text: str, kind: str, t: float, end_of_speech: bool = False, corrected_books: bool = False) -> list[DetectedEvent]:
        toks = tokenize(text)
        if kind == "final":
            self.final.extend(toks)
            self.partial = []
        else:
            self.partial = toks
        if len(self.final) > _WINDOW_TOKENS:
            cut = len(self.final) - _WINDOW_TOKENS
            self.final = self.final[cut:]
            self.base += cut
            self.emitted = {k: v for k, v in self.emitted.items() if k >= self.base - 50}
        return self._scan(t, end_of_speech and kind == "final", corrected_books)

    # ------------------------------------------------------------ core
    def _closed(self, all_toks: list[Token], end: int, at_end_of_speech: bool) -> bool:
        if end < len(all_toks):
            nxt = all_toks[end]
            if nxt.kind == "end":
                # Whisper ends every guess with "." even mid-sentence ("me to John 3."):
                # a full stop only counts if more words follow it, or the speaker paused.
                return end + 1 < len(all_toks) or at_end_of_speech
            return nxt.kind == "word" and nxt.text not in _PENDING_WORDS
        return at_end_of_speech

    def _scan(self, t: float, end_of_speech: bool, corrected: bool) -> list[DetectedEvent]:
        all_toks = self.final + self.partial
        n_final = len(self.final)
        events: list[DetectedEvent] = []
        seen_partial: set[tuple[int, str]] = set()
        for item in self.parser.parse(all_toks, self.ctx, now=t):
            key = self.base + item.start
            in_final = item.end <= n_final
            closed = self._closed(all_toks, item.end, end_of_speech)
            if isinstance(item, TranslationMention):
                if closed:
                    ev = self._translation(item, key, t, in_final)
                    if ev:
                        events.append(ev)
                continue
            ref = str(item.ref)
            if not in_final:
                seen_partial.add((key, ref))
            # Two passes in a row agree on a reference with a verse (it may just have moved into the settled text).
            continuing = item.end < len(all_toks) and all_toks[item.end].kind in ("word", "dash", "colon") and all_toks[item.end].text in _PENDING_WORDS | {"-", ":"}
            stable = item.has_verse and (key, ref) in self.prev_partial and not continuing
            if not (closed or stable):
                continue
            key = self._existing_key(key, self.base + item.end)
            ev = self._candidate(item, key, ref, t, in_final, corrected)
            if ev:
                events.append(ev)
        self.prev_partial = seen_partial
        return events

    def _existing_key(self, start: int, end: int) -> int:
        """An earlier pick covering the same words (it may have started a word earlier, e.g. on
        "the book of Isaiah" before the window was trimmed to "Isaiah") keeps its key."""
        if start in self.emitted:
            return start
        for k, e in self.emitted.items():
            if k < end and e.end > start and not e.ref.startswith("translation:"):
                return k
        return start

    def _decide(self, cand: Candidate, in_final: bool, corrected: bool) -> tuple[str, float] | None:
        conf = cand.confidence - (0.0 if in_final else 0.03) - (0.1 if corrected else 0.0)
        if conf < self.min_confidence:
            return None
        mode = "auto" if conf >= self.auto_threshold and cand.has_verse else "queue"
        return mode, round(conf, 3)

    def _candidate(self, cand: Candidate, key: int, ref: str, t: float, in_final: bool, corrected: bool) -> DetectedEvent | None:
        prev = self.emitted.get(key)
        if prev:
            old = Ref.parse(prev.ref) if not prev.ref.startswith("translation:") else None
            if old and old.verse is not None and cand.ref.verse is None:
                return None  # never downgrade "Hebrews 11:6" to "Hebrews 11"
            new = cand.ref
            same_place = old is not None and (old.book, old.chapter) == (new.book, new.chapter)
            to_verse = same_place and old.verse is None and new.verse is not None  # "Psalm 91" -> "Psalm 91:1"
            to_range = same_place and old.verse == new.verse and old.end_verse is None and new.end_verse is not None  # 91:1 -> 91:1-4
            if prev.from_final and not (to_verse or to_range):
                return None  # settled results are only ever extended, never changed
            if prev.ref == ref:
                prev.from_final = prev.from_final or in_final  # partial result confirmed
                return None
            # else: the text at this position changed ("John 3:16" -> "John 3:16-18"): revise
        if cand.form in ("context", "next") and key < self.ctx_key:
            return None  # "verse 5" said before the chapter it would now be read against
        # Same reference said again within a few seconds (or re-heard at a shifted position).
        if not prev and any(e.ref == ref and t - e.t < _DUPLICATE_S for e in self.emitted.values()):
            return None
        decided = self._decide(cand, in_final, corrected)
        if not decided:
            return None
        mode, conf = decided
        translation = self.ctx.translation
        meta: dict[str, object] = {"form": cand.form, "reasons": cand.reasons, "source": "final" if in_final else "partial", "display": cand.ref.display()}
        if prev:
            meta["replaces"] = prev.ref
        ev = DetectedEvent(t=t, type="verse", ref=ref, mode=mode, confidence=conf, translation=translation, meta=meta)  # type: ignore[arg-type]
        self.emitted[key] = _Emitted(ref, translation, in_final, t, self.base + cand.end)
        self._set_context(cand.ref, t)
        if cand.form not in ("context", "next"):
            self.ctx_key = max(self.ctx_key, key)
        self.last_event = ev
        return ev

    def _translation(self, tm: TranslationMention, key: int, t: float, in_final: bool) -> DetectedEvent | None:
        prev = self.emitted.get(key)
        if prev:
            return None
        self.emitted[key] = _Emitted(f"translation:{tm.code}", tm.code, in_final, t)
        self.ctx.translation = tm.code
        last = self.last_event
        if last is None or t - last.t > _TRANSLATION_ATTACH_S or last.translation == tm.code:
            return None
        ev = DetectedEvent(
            t=t, type="verse", ref=last.ref, mode=last.mode, confidence=last.confidence, translation=tm.code,
            meta={**last.meta, "replaces": last.ref, "source": "translation call"},
        )
        for e in self.emitted.values():
            if e.ref == last.ref:
                e.translation = tm.code
        self.last_event = ev
        return ev

    def _set_context(self, ref: Ref, t: float) -> None:
        self.ctx.book = ref.book
        self.ctx.chapter = ref.end_chapter or ref.chapter
        self.ctx.verse = ref.end_verse or ref.verse
        self.ctx.t = t
