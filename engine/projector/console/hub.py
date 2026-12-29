"""Console hub: everything the operator sees and every command they can give.

Consoles connect over WebSocket (``/ws/console``) and get:

    init        the whole state when they connect
    transcript  {kind: partial|final, text}
    queue       the waiting picks (newest first)
    live        what's on the screens (slide, blackout, page)
    preview     what's in the preview pane
    settings    auto-projection, detection, default translation
    log         one new service-log line
    level       input level (dBFS) and whether someone is speaking, ~10x a second
    result      the answer to a command (with the console's ``req`` id)

Commands arrive as ``{"cmd": NAME, ...}`` (see ``COMMANDS``) over the WebSocket or
``POST /api/command``. The live engine (``projector.live``) feeds transcript and
queue items in; the operator can run everything by hand without it too.

Every change to the screens goes in the service log (``data/logs/service-YYYY-MM-DD.jsonl``):
time, what, reference, translation, who put it up (auto / queue / operator) and confidence.
"""

from __future__ import annotations

import asyncio
import csv
import io
import itertools
import json
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from projector.bible.store import BibleStore
from projector.console.search import Searcher
from projector.display.hub import DisplayHub
from projector.display.slides import Slide, passage_slide, ref_title, song_slide, text_slide
from projector.songs.library import SongLibrary
from projector.events import DetectedEvent

LOG_DIR = Path(__file__).resolve().parents[3] / "data" / "logs"
_qids = itertools.count(1)


@dataclass
class QueueItem:
    ref: str
    display: str
    confidence: float
    translation: str | None = None
    reason: str = ""  # e.g. "verse 31 from context"
    heard: str = ""  # the words it came from
    would_auto: bool = False  # the engine was sure enough to auto-project, but auto was off
    id: int = field(default_factory=lambda: next(_qids))
    at: float = field(default_factory=time.time)


@dataclass
class Settings:
    auto: bool = True  # confident picks go on screen by themselves
    detection: bool = True  # listen for references at all (turn off during worship)
    follow: bool = True  # recognise songs and move song slides with the singing
    suggest: bool = True  # suggest scripture the sermon alludes to (never shown by itself)
    translation: str = ""  # default translation; "" = the store's default
    ccli_licence: str = ""  # the church's CCLI licence number, shown on CCLI song slides
    song_lines: int = 4  # lines per song slide


class CommandError(ValueError):
    pass


class ConsoleHub:
    def __init__(self, display: DisplayHub, bible: BibleStore, log_dir: Path | None = LOG_DIR, queue_size: int = 30, songs: SongLibrary | None = None, state_path: Path | None = None) -> None:
        self.display = display
        self.bible = bible
        self.songs = songs if songs is not None else SongLibrary.load()
        self.searcher = Searcher(bible)
        self.settings = Settings(translation=bible.default if bible.translations else "")
        self.queue: deque[QueueItem] = deque(maxlen=queue_size)
        self.suggestions: deque[dict] = deque(maxlen=6)
        self.transcript: deque[str] = deque(maxlen=300)
        self.partial = ""
        self.log: list[dict] = []
        self.log_dir = log_dir
        self.clients: set = set()
        self.level = {"db": -100.0, "speech": False}
        self.engine_status = "not listening"
        self.preview_qid: int | None = None  # queue item shown in preview, if any
        self._tasks: set = set()
        self.state_path = state_path  # crash recovery (projector.state); None = don't save
        display.listeners.append(self._on_display)

    # ------------------------------------------------------------ outgoing
    def init_message(self) -> dict:
        return {
            "type": "init",
            "transcript": list(self.transcript)[-80:],
            "partial": self.partial,
            "queue": [asdict(q) for q in self.queue],
            "suggestions": list(self.suggestions),
            "live": self._live(),
            "preview": self.display.preview.to_dict() if self.display.preview else None,
            "settings": asdict(self.settings),
            "translations": [{"code": c, "name": self.bible.meta(c).name} for c in self.bible.translations],
            "themes": {k: v.get("label", k) for k, v in self.display.themes.items()},
            "layout_themes": self.display.layout_themes,
            "log": self.log[-100:],
            "engine": self.engine_status,
            "displays": self.display.status()["displays"],
        }

    def _live(self) -> dict:
        return {"slide": self.display.live.to_dict() if self.display.live else None, "blackout": self.display.blackout, "page": self.display.page}

    async def send_all(self, msg: dict) -> None:
        data = json.dumps(msg, ensure_ascii=False)
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_str(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    def save_state(self) -> None:
        if self.state_path is None:
            return
        from projector import state

        d = self.display
        try:
            state.save(self.state_path, {
                "live": d.live.to_dict() if d.live else None,
                "preview": d.preview.to_dict() if d.preview else None,
                "page": d.page, "blackout": d.blackout, "layout_themes": d.layout_themes,
                "settings": asdict(self.settings),
            })
        except OSError:
            pass  # a full disk must not stop the service

    def _on_display(self, msg: dict) -> None:
        """Display hub listener (runs synchronously, so the log keeps the true order of events).
        Keeps consoles in step with the screens and writes the service log."""
        kind = msg.get("type")
        if kind in ("show", "clear", "blackout", "page", "preview", "theme"):
            self.save_state()
        if kind in ("show", "clear", "blackout", "page"):
            self._spawn(self.send_all({"type": "live", **self._live()}))
        if kind == "preview":
            self._spawn(self.send_all({"type": "preview", "slide": msg.get("slide")}))
        if kind == "theme":
            self._spawn(self.send_all({"type": "themes", "layout_themes": self.display.layout_themes}))
        if kind == "show":
            s = msg["slide"]
            self._log_now("show", ref=s.get("ref"), title=s.get("title"), translation=s.get("translation"), source=s.get("source") or "operator", confidence=s.get("confidence"), qid=s.get("qid"), kind=s.get("kind") if s.get("kind") != "verse" else None, ccli=s.get("ccli"))
        elif kind == "clear":
            self._log_now("clear")
        elif kind == "blackout":
            self._log_now("blackout on" if msg.get("on") else "blackout off")

    def _spawn(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _log_now(self, action: str, **kw) -> dict:
        entry = {"time": datetime.now().isoformat(timespec="seconds"), "action": action, **{k: v for k, v in kw.items() if v not in (None, "")}}
        self.log.append(entry)
        if self.log_dir is not None:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            with (self.log_dir / f"service-{entry['time'][:10]}.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._spawn(self.send_all({"type": "log", "entry": entry}))
        return entry

    async def _log(self, action: str, **kw) -> None:
        self._log_now(action, **kw)

    def log_csv(self) -> str:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=["time", "action", "title", "ref", "translation", "source", "confidence"], extrasaction="ignore")
        w.writeheader()
        for e in self.log:
            w.writerow(e)
        return buf.getvalue()

    # ------------------------------------------------------------ from the live engine
    async def add_transcript(self, kind: str, text: str) -> None:
        if kind == "final":
            if text.strip():
                self.transcript.append(text.strip())
            self.partial = ""
        else:
            self.partial = text
        await self.send_all({"type": "transcript", "kind": kind, "text": text})

    async def add_to_queue(self, ev: DetectedEvent, heard: str = "") -> QueueItem:
        reasons = ev.meta.get("reasons") if ev.meta else None
        title = f"♪ {ev.meta.get('title', ev.ref)}" if ev.type == "song" else ref_title(ev.ref)
        reason = "song recognised from the singing" if ev.type == "song" else "; ".join(reasons or [])
        item = QueueItem(ev.ref, title, ev.confidence, ev.translation, reason, heard, would_auto=ev.mode == "auto")
        # The same reference again (or a revision of a queued one) replaces the older entry.
        replaces = ev.meta.get("replaces") if ev.meta else None
        for old in list(self.queue):
            if old.ref in (ev.ref, replaces):
                self.queue.remove(old)
                self._log_now("superseded", ref=old.ref, qid=old.id, by=ev.ref)
        self.queue.appendleft(item)
        await self.send_all({"type": "queue", "items": [asdict(q) for q in self.queue]})
        await self._log("queued", ref=item.ref, title=item.display, confidence=item.confidence, would_auto=item.would_auto or None, qid=item.id)
        return item

    async def add_suggestion(self, ev: DetectedEvent) -> dict | None:
        """A passage the sermon seems to allude to. Shown in its own panel; never on screen by itself."""
        code, _ = self.bible.resolve(self.settings.translation or None)
        try:
            p = self.bible.get(ev.ref, code)
        except (ValueError, KeyError):
            return None
        if not p.found:
            return None
        item = {"id": next(_qids), "ref": ev.ref, "display": ref_title(ev.ref), "confidence": ev.confidence,
                "reading": bool(ev.meta.get("reading")), "text": p.text[:220], "heard": str(ev.meta.get("heard", ""))[-100:], "at": time.time()}
        for old in list(self.suggestions):
            if old["ref"] == ev.ref:
                self.suggestions.remove(old)
        self.suggestions.appendleft(item)
        await self.send_all({"type": "suggestions", "items": list(self.suggestions)})
        self._log_now("suggested", ref=ev.ref, title=item["display"], confidence=ev.confidence, reading=item["reading"] or None, sid=item["id"])
        return item

    def _take_suggestion(self, sid: int) -> dict:
        for s in self.suggestions:
            if s["id"] == sid:
                return s
        raise CommandError("that suggestion is no longer there")

    async def set_level(self, db: float, speech: bool) -> None:
        self.level = {"db": round(db, 1), "speech": speech}
        await self.send_all({"type": "level", **self.level})

    async def set_engine_status(self, status: str) -> None:
        if status != self.engine_status:
            import logging

            logging.getLogger("projector.engine").info("status: %s", status)
        self.engine_status = status
        await self.send_all({"type": "engine", "status": status})

    # ------------------------------------------------------------ slides
    def slide_for(self, ref: str, translation: str | None = None, source: str = "operator", confidence: float | None = None) -> Slide:
        requested = translation or self.settings.translation or None
        code, _ = self.bible.resolve(requested)
        try:
            passage = self.bible.get(ref, code)
        except (ValueError, KeyError) as exc:
            raise CommandError(str(exc)) from None
        if not passage.found:
            raise CommandError(f"{ref} isn't in {code}")
        slide = passage_slide(passage, self.bible.meta(code), requested)
        slide.source, slide.confidence = source, confidence
        return slide

    def _take(self, qid: int) -> QueueItem:
        for q in self.queue:
            if q.id == qid:
                return q
        raise CommandError("that item is no longer in the queue")

    async def _queue_changed(self) -> None:
        await self.send_all({"type": "queue", "items": [asdict(q) for q in self.queue]})

    # ------------------------------------------------------------ commands
    async def command(self, msg: dict) -> dict:
        name = msg.get("cmd", "")
        fn = COMMANDS.get(name)
        if fn is None:
            raise CommandError(f"unknown command {name!r}")
        return await fn(self, msg) or {}


async def _show_ref(h: ConsoleHub, m: dict):
    slide = await h.display.show(h.slide_for(m["ref"], m.get("translation")))
    return {"slide": slide.to_dict()}


async def _preview_ref(h: ConsoleHub, m: dict):
    slide = h.slide_for(m["ref"], m.get("translation"))
    await h.display.set_preview(slide)
    return {"slide": slide.to_dict()}


async def _show_text(h: ConsoleHub, m: dict):
    slide = text_slide(m.get("title", ""), m.get("text", ""))
    slide.source = "operator"
    if m.get("preview"):
        await h.display.set_preview(slide)
    else:
        await h.display.show(slide)
    return {"slide": slide.to_dict()}


async def _go_live(h: ConsoleHub, m: dict):
    preview = h.display.preview
    if preview is not None and preview.source == "queue" and h.preview_qid is not None:
        preview.qid = h.preview_qid
    # a queue item keeps "queue" as its source in the log; anything else is the operator's
    slide = await h.display.take_preview(m.get("source") or (preview.source if preview and preview.source else "operator"))
    if slide is None:
        raise CommandError("nothing in preview")
    if slide.source == "queue" and h.preview_qid is not None:  # it was a queue item: it's done now
        for q in list(h.queue):
            if q.id == h.preview_qid:
                h.queue.remove(q)
                await h._queue_changed()
        h.preview_qid = None
    return {"slide": slide.to_dict()}


def _queue_slide(h: ConsoleHub, q: QueueItem, translation: str | None = None) -> Slide:
    if q.ref.startswith("song:"):
        slide = _song(h, {"id": q.ref[5:].split("#")[0]})
        slide.source, slide.confidence = "queue", q.confidence
        return slide
    return h.slide_for(q.ref, translation or q.translation, source="queue", confidence=q.confidence)


async def _show_queue(h: ConsoleHub, m: dict):
    q = h._take(int(m["id"]))
    slide = _queue_slide(h, q, m.get("translation"))
    slide.qid = q.id
    h.queue.remove(q)
    await h._queue_changed()
    await h.display.show(slide)
    return {"slide": slide.to_dict()}


async def _preview_queue(h: ConsoleHub, m: dict):
    q = h._take(int(m["id"]))
    slide = _queue_slide(h, q)
    h.preview_qid = q.id
    await h.display.set_preview(slide)
    return {"slide": slide.to_dict()}


async def _dismiss(h: ConsoleHub, m: dict):
    q = h._take(int(m["id"]))
    h.queue.remove(q)
    await h._queue_changed()
    await h._log("dismissed", ref=q.ref, title=q.display, confidence=q.confidence, would_auto=q.would_auto or None, qid=q.id)


async def _clear_queue(h: ConsoleHub, m: dict):
    n = len(h.queue)
    h.queue.clear()
    await h._queue_changed()
    await h._log("queue cleared", count=n)


async def _clear(h: ConsoleHub, m: dict):
    await h.display.clear()


async def _blackout(h: ConsoleHub, m: dict):
    await h.display.set_blackout(bool(m.get("on", not h.display.blackout)))


async def _undo(h: ConsoleHub, m: dict):
    await h._log("undo", ref=h.display.live.ref if h.display.live else None)
    s = await h.display.undo()
    return {"slide": s.to_dict() if s else None}


async def _page(h: ConsoleHub, m: dict):
    await h.display.set_page(m.get("page", "next"))


async def _settings(h: ConsoleHub, m: dict):
    if "auto" in m:
        h.settings.auto = bool(m["auto"])
    if "detection" in m:
        h.settings.detection = bool(m["detection"])
    if "follow" in m:
        h.settings.follow = bool(m["follow"])
    if "suggest" in m:
        h.settings.suggest = bool(m["suggest"])
    if "ccli_licence" in m:
        h.settings.ccli_licence = str(m["ccli_licence"]).strip()
    if m.get("translation"):
        code = str(m["translation"]).upper()
        if not h.bible.has(code):
            raise CommandError(f"{code} isn't installed")
        h.settings.translation = code
    await h.send_all({"type": "settings", **asdict(h.settings)})
    h.save_state()
    return asdict(h.settings)


async def _live_in(h: ConsoleHub, m: dict):
    """Show what's live in another translation (same verses)."""
    live = h.display.live
    if live is None or live.kind != "verse":
        raise CommandError("no verse on screen")
    slide = h.slide_for(live.ref, m["translation"], source="operator")  # the operator's own change
    await h.display.show(slide)
    return {"slide": slide.to_dict()}


async def _search(h: ConsoleHub, m: dict):
    q = m.get("q", "")
    res = await asyncio.get_running_loop().run_in_executor(None, h.searcher.search, q, m.get("translation") or h.settings.translation or None)
    res["songs"] = h.songs.search(q, limit=8)
    return res


def _song(h: ConsoleHub, m: dict) -> Slide:
    try:
        song = h.songs.get(m["id"])
    except KeyError as exc:
        raise CommandError(str(exc)) from None
    slide = song_slide(song, h.settings.ccli_licence, h.settings.song_lines)
    slide.source = "operator"
    return slide


async def _show_song(h: ConsoleHub, m: dict):
    slide = await h.display.show(_song(h, m))
    if m.get("page"):
        await h.display.set_page(int(m["page"]))
    return {"slide": slide.to_dict()}


async def _preview_song(h: ConsoleHub, m: dict):
    slide = _song(h, m)
    await h.display.set_preview(slide)
    return {"slide": slide.to_dict()}


async def _theme(h: ConsoleHub, m: dict):
    try:
        await h.display.set_theme(m.get("layout", "fullscreen"), m["theme"])
    except KeyError as exc:
        raise CommandError(str(exc)) from None


async def _suggestion(h: ConsoleHub, m: dict, live: bool):
    sg = h._take_suggestion(int(m["id"]))
    slide = h.slide_for(sg["ref"], m.get("translation"), source="suggestion", confidence=sg["confidence"])
    if live:
        h.suggestions.remove(sg)
        await h.send_all({"type": "suggestions", "items": list(h.suggestions)})
        await h.display.show(slide)
    else:
        await h.display.set_preview(slide)
    return {"slide": slide.to_dict()}


async def _show_suggestion(h: ConsoleHub, m: dict):
    return await _suggestion(h, m, live=True)


async def _preview_suggestion(h: ConsoleHub, m: dict):
    return await _suggestion(h, m, live=False)


async def _dismiss_suggestion(h: ConsoleHub, m: dict):
    sg = h._take_suggestion(int(m["id"]))
    h.suggestions.remove(sg)
    await h.send_all({"type": "suggestions", "items": list(h.suggestions)})
    h._log_now("suggestion dismissed", ref=sg["ref"], sid=sg["id"])


COMMANDS = {
    "show_ref": _show_ref,
    "preview_ref": _preview_ref,
    "show_text": _show_text,
    "go_live": _go_live,
    "show_queue": _show_queue,
    "preview_queue": _preview_queue,
    "dismiss": _dismiss,
    "clear_queue": _clear_queue,
    "clear": _clear,
    "blackout": _blackout,
    "undo": _undo,
    "page": _page,
    "settings": _settings,
    "live_in": _live_in,
    "search": _search,
    "show_song": _show_song,
    "show_suggestion": _show_suggestion,
    "preview_suggestion": _preview_suggestion,
    "dismiss_suggestion": _dismiss_suggestion,
    "preview_song": _preview_song,
    "theme": _theme,
}
