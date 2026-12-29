"""Song recognition and line following from transcribed singing.

1. **Which song?** Each settled chunk of transcript is matched against every song line in
   the library (``projector.songs.match``). A song is named only when at least ~two of
   its lines have been matched recently and clearly better than any other song. That gives
   a ``song`` event (``ref = "song:<id>"``).

2. **Where are we?** Once the song is known (named here, or put live by the operator),
   the follower tracks the slide being sung. It compares the most recent words with every
   slide, prefers the next slide, but follows jumps (back to verse 1, to the chorus) when
   the words say so. Each move gives a ``song_line`` event
   (``ref = "song:<id>#<first line of the slide>"``, ``meta["page"]`` = slide index).

   It decides only from words heard *since its last move*, so the end of the previous slide
   (still in the window) can't pull it back.

3. **Slightly early:** when the last line of a slide is nearly finished, it moves to the
   next slide in the sung order, as an operator would (``meta["predicted"]``). If the
   worship leader goes elsewhere, the next lines correct it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from projector.events import DetectedEvent, TranscriptSegment
from projector.songs.match import LyricIndex, tokens
from projector.songs.model import Song

ID_WINDOW = 14
FOLLOW_WINDOW = 9
EVIDENCE_S = 45.0


@dataclass
class _Evidence:
    lines: dict[int, tuple[float, float]] = field(default_factory=dict)  # line -> (coverage, t)

    def score(self, now: float) -> float:
        live = {n: c for n, (c, t) in self.lines.items() if now - t <= EVIDENCE_S}
        pairs = sum(1 for n in live if n + 1 in live)
        return sum(live.values()) + 0.3 * pairs


class SongDetector:
    def __init__(self, songs, lines_per_slide: int = 4, id_threshold: float = 1.4, follow_threshold: float = 0.55, predict: bool = True) -> None:
        self.library = {s.id: s for s in songs}
        self.index = LyricIndex(songs)
        self.lines_per_slide = lines_per_slide
        self.id_threshold = id_threshold
        self.follow_threshold = follow_threshold
        self.predict = predict
        self.reset()

    def reset(self) -> None:
        self.final: list[str] = []
        self.partial: list[str] = []
        self.evidence: dict[str, _Evidence] = {}
        self.song: Song | None = None
        self.pages: list[dict] = []
        self.page = 0
        self.moved_at = 0  # number of final words when we last moved
        self.predicted_from: int | None = None
        self._line_words: dict[int, list[str]] = {}
        self._last_chunk = 0
        self.seq: list[tuple[int, int]] = []  # (slide, line) in sung order
        self.section_starts: set[int] = set()
        self.pos = -1  # index in seq of the line being sung

    # ------------------------------------------------------------ control from outside
    def set_song(self, song_id: str, page: int = 0) -> None:
        """The operator put this song live (or it was recognised): follow it from ``page``."""
        song = self.library[song_id]
        self.song = song
        self.pages = song.slides(self.lines_per_slide)
        self._line_words = {n: tokens(t) for n, _sid, t in song.numbered_lines()}
        self.seq = [(k, line) for k, pg in enumerate(self.pages) for line in range(pg["first_line"], pg["last_line"] + 1)]
        self.section_starts = {j for j, (k, line) in enumerate(self.seq) if j == 0 or self.pages[k]["section"] != self.pages[self.seq[j - 1][0]]["section"] or (k != self.seq[j - 1][0] and line == self.pages[k]["first_line"] and self.pages[k]["label"].endswith(("(1/2)", "(1/3)")))}
        self.page = max(0, min(page, len(self.pages) - 1))
        self.pos = self._first_index(self.page) - 1  # expecting the first line of that slide
        self.moved_at = len(self.final)
        self.predicted_from = None

    def _first_index(self, page: int) -> int:
        return next((j for j, (k, _) in enumerate(self.seq) if k == page), 0)

    def set_page(self, page: int) -> None:
        """The operator moved the slide by hand: follow on from there."""
        if self.song:
            self.page = max(0, min(page, len(self.pages) - 1))
            self.pos = self._first_index(self.page) - 1
            self.moved_at = len(self.final)
            self.predicted_from = None

    def stop(self) -> None:
        self.song, self.pages, self.page = None, [], 0

    # ------------------------------------------------------------ input
    def feed(self, segment: TranscriptSegment) -> list[DetectedEvent]:
        t = segment.available_at if segment.available_at is not None else segment.t1
        return self.update(segment.text, "final" if segment.final else "partial", t)

    def update(self, text: str, kind: str, t: float, end_of_speech: bool = False) -> list[DetectedEvent]:
        ws = tokens(text)
        events: list[DetectedEvent] = []
        if kind == "final":
            self._last_chunk = len(ws)
            self.final.extend(ws)
            self.partial = []
            if len(self.final) > 400:
                cut = len(self.final) - 200
                self.final = self.final[cut:]
                self.moved_at = max(0, self.moved_at - cut)
            events += self._identify(t)
        else:
            self.partial = ws
        if self.song:
            events += self._follow(t)
        return events

    # ------------------------------------------------------------ 1. which song
    def _identify(self, t: float) -> list[DetectedEvent]:
        window = self.final[-ID_WINDOW:]
        if len(window) < 3:
            return []
        for k in self.index.candidates(window):
            lr = self.index.lines[k]
            cov, a = self.index.coverage(window, lr.words)
            if cov >= 0.6 and (a.l_end - a.l_start) >= min(3, len(lr.words)):
                ev = self.evidence.setdefault(lr.song, _Evidence())
                old = ev.lines.get(lr.line)
                if old is None or cov >= old[0] or t - old[1] > 5:
                    ev.lines[lr.line] = (max(cov, old[0] if old and t - old[1] <= EVIDENCE_S else 0.0), t)
        ranked = sorted(((ev.score(t), sid) for sid, ev in self.evidence.items()), reverse=True)
        if not ranked:
            return []
        best, sid = ranked[0]
        second = ranked[1][0] if len(ranked) > 1 else 0.0
        if second > 0.6 * best:
            return []
        if best < self.id_threshold and not self._one_strong_line(sid, t, second):
            return []
        if self.song is not None and self.song.id == sid:
            return []
        latest = max(self.evidence[sid].lines.items(), key=lambda kv: kv[1][1])[0]
        self.set_song(sid, self._page_of_line(sid, latest))
        self.pos = max(-1, next((j for j, (k, line) in enumerate(self.seq) if line == latest), 0) - 1)
        self.moved_at = max(0, len(self.final) - self._last_chunk)  # the line just heard still counts for following
        conf = round(min(0.99, 0.5 + 0.15 * best), 3)  # one strong line: ~0.63; two lines: ~0.75+
        song = self.library[sid]
        return [DetectedEvent(t=t, type="song", ref=f"song:{sid}", mode="queue", confidence=conf,
                              meta={"title": song.title, "page": self.page, "score": round(best, 2), "runner_up": round(second, 2)})]

    def _one_strong_line(self, sid: str, t: float, second: float) -> bool:
        """One long, closely matched line and no other song in sight is enough to *offer* the
        song (it goes to the operator's queue). Two lines remain the normal rule."""
        if second > 0:
            return False
        live = [(n, c) for n, (c, tt) in self.evidence[sid].lines.items() if t - tt <= EVIDENCE_S]
        return any(c >= 0.85 and len(self._words_of(sid, n)) >= 5 for n, c in live)

    def _words_of(self, sid: str, line: int) -> list[str]:
        return next((lr.words for lr in self.index.lines if lr.song == sid and lr.line == line), [])

    def _page_of_line(self, sid: str, line: int) -> int:
        pages = self.library[sid].slides(self.lines_per_slide) if not self.song or self.song.id != sid else self.pages
        for i, p in enumerate(pages):
            if p["first_line"] <= line <= p["last_line"]:
                return i
        return 0

    # ------------------------------------------------------------ 2. where are we
    def _follow(self, t: float) -> list[DetectedEvent]:
        """Track the line being sung, in sung order (``self.seq``), and move the slide with it.

        Songs repeat lines (a chorus often sings the same line twice), so the position is a
        place in the sung sequence, not just a line: the next expected line is favoured,
        then the start of a section (the usual jump: back to the chorus, verse 1 again)."""
        all_words = self.final + self.partial
        window = all_words[-FOLLOW_WINDOW:]
        new_start = self.moved_at - (len(all_words) - len(window))
        if len(window) - max(new_start, 0) < 2:
            return []
        cov_of: dict[int, tuple[float, float]] = {}  # line -> (coverage, progress)
        for line, lw in self._line_words.items():
            cov, a = self.index.coverage(window, lw)
            if a.q_end < len(window) - 2 or a.q_end - max(a.q_start, new_start) < 2:
                continue  # not being sung right now / not enough new words
            if cov >= self.follow_threshold:
                cov_of[line] = (cov, a.l_end / max(1, len(lw)))
        if not cov_of:
            return []
        best = None
        for j, (page, line) in enumerate(self.seq):
            if line not in cov_of:
                continue
            cov, progress = cov_of[line]
            key = (cov + self._prior(j), j > self.pos, -abs(j - self.pos - 1))  # ties: ahead of us, then nearest
            if best is None or key > best[0]:
                best = (key, j, cov, progress)
        _, j, cov, progress = best  # type: ignore[misc]
        events: list[DetectedEvent] = []
        self.pos = j
        page = self.seq[j][0]
        if page != self.page:
            events.append(self._move(page, t, cov, predicted=False))
        last_of_page = j + 1 >= len(self.seq) or self.seq[j + 1][0] != page
        if self.predict and last_of_page and progress >= 0.8 and j + 1 < len(self.seq) and self.predicted_from != j:
            self.predicted_from = j
            events.append(self._move(self.seq[j + 1][0], t, cov, predicted=True))
        return events

    def _prior(self, j: int) -> float:
        d = j - self.pos
        if d == 1:
            return 0.25  # the next line: by far the most likely
        if d == 0:
            return 0.1  # still on the same line
        if d == 2:
            return 0.05  # recogniser missed a line
        if j in self.section_starts:
            return 0.0  # jumping to the start of a section: chorus, verse 1 again...
        return -0.2

    def _move(self, k: int, t: float, cov: float, predicted: bool) -> DetectedEvent:
        self.page = k
        self.moved_at = len(self.final) + len(self.partial)
        pg = self.pages[k]
        assert self.song is not None
        return DetectedEvent(t=t, type="song_line", ref=f"song:{self.song.id}#{pg['first_line']}", mode="auto", confidence=round(cov, 3),
                             meta={"page": k, "label": pg["label"], "predicted": predicted})
