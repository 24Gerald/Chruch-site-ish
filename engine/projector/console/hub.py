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
from projector.display.slides import Slide, passage_slide, ref_title, text_slide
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
    id: int = field(default_factory=lambda: next(_qids))
    at: float = field(default_factory=time.time)


@dataclass
class Settings:
    auto: bool = True  # confident picks go on screen by themselves
    detection: bool = True  # listen for references at all (turn off during worship)
    translation: str = ""  # default translation; "" = the store's default


class CommandError(ValueError):
    pass


class ConsoleHub:
    def __init__(self, display: DisplayHub, bible: BibleStore, log_dir: Path | None = LOG_DIR, queue_size: int = 30) -> None:
        self.display = display
        self.bible = bible
        self.searcher = Searcher(bible)
        self.settings = Settings(translation=bible.default if bible.translations else "")
        self.queue: deque[QueueItem] = deque(maxlen=queue_size)
        self.transcript: deque[str] = deque(maxlen=300)
        self.partial = ""
        self.log: list[dict] = []
        self.log_dir = log_dir
        self.clients: set = set()
        self.level = {"db": -100.0, "speech": False}
        self.engine_status = "not listening"
        self.preview_qid: int | None = None  # queue item shown in preview, if any
        display.listeners.append(self._on_display)

    # ------------------------------------------------------------ outgoing
    def init_message(self) -> dict:
        return {
            "type": "init",
            "transcript": list(self.transcript)[-80:],
            "partial": self.partial,
            "queue": [asdict(q) for q in self.queue],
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

    async def _on_display(self, msg: dict) -> None:
        """Display hub listener: keep consoles in step with the screens, and write the log."""
        kind = msg.get("type")
        if kind in ("show", "clear", "blackout", "page"):
            await self.send_all({"type": "live", **self._live()})
        if kind == "preview":
            await self.send_all({"type": "preview", "slide": msg.get("slide")})
        if kind == "theme":
            await self.send_all({"type": "themes", "layout_themes": self.display.layout_themes})
        if kind == "show":
            s = msg["slide"]
            await self._log("show", ref=s.get("ref"), title=s.get("title"), translation=s.get("translation"), source=s.get("source") or "operator", confidence=s.get("confidence"))
        elif kind == "clear":
            await self._log("clear")
        elif kind == "blackout":
            await self._log("blackout on" if msg.get("on") else "blackout off")

    async def _log(self, action: str, **kw) -> None:
        entry = {"time": datetime.now().isoformat(timespec="seconds"), "action": action, **{k: v for k, v in kw.items() if v not in (None, "")}}
        self.log.append(entry)
        if self.log_dir is not None:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            with (self.log_dir / f"service-{entry['time'][:10]}.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        await self.send_all({"type": "log", "entry": entry})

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
        item = QueueItem(ev.ref, ref_title(ev.ref), ev.confidence, ev.translation, "; ".join(reasons or []), heard)
        # The same reference again (or a revision of a queued one) replaces the older entry.
        replaces = ev.meta.get("replaces") if ev.meta else None
        for old in list(self.queue):
            if old.ref in (ev.ref, replaces):
                self.queue.remove(old)
        self.queue.appendleft(item)
        await self.send_all({"type": "queue", "items": [asdict(q) for q in self.queue]})
        return item

    async def set_level(self, db: float, speech: bool) -> None:
        self.level = {"db": round(db, 1), "speech": speech}
        await self.send_all({"type": "level", **self.level})

    async def set_engine_status(self, status: str) -> None:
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


async def _show_queue(h: ConsoleHub, m: dict):
    q = h._take(int(m["id"]))
    slide = h.slide_for(q.ref, m.get("translation") or q.translation, source="queue", confidence=q.confidence)
    h.queue.remove(q)
    await h._queue_changed()
    await h.display.show(slide)
    return {"slide": slide.to_dict()}


async def _preview_queue(h: ConsoleHub, m: dict):
    q = h._take(int(m["id"]))
    slide = h.slide_for(q.ref, q.translation, source="queue", confidence=q.confidence)
    h.preview_qid = q.id
    await h.display.set_preview(slide)
    return {"slide": slide.to_dict()}


async def _dismiss(h: ConsoleHub, m: dict):
    h.queue.remove(h._take(int(m["id"])))
    await h._queue_changed()


async def _clear_queue(h: ConsoleHub, m: dict):
    h.queue.clear()
    await h._queue_changed()


async def _clear(h: ConsoleHub, m: dict):
    await h.display.clear()


async def _blackout(h: ConsoleHub, m: dict):
    await h.display.set_blackout(bool(m.get("on", not h.display.blackout)))


async def _undo(h: ConsoleHub, m: dict):
    s = await h.display.undo()
    return {"slide": s.to_dict() if s else None}


async def _page(h: ConsoleHub, m: dict):
    await h.display.set_page(m.get("page", "next"))


async def _settings(h: ConsoleHub, m: dict):
    if "auto" in m:
        h.settings.auto = bool(m["auto"])
    if "detection" in m:
        h.settings.detection = bool(m["detection"])
    if m.get("translation"):
        code = str(m["translation"]).upper()
        if not h.bible.has(code):
            raise CommandError(f"{code} isn't installed")
        h.settings.translation = code
    await h.send_all({"type": "settings", **asdict(h.settings)})
    return asdict(h.settings)


async def _live_in(h: ConsoleHub, m: dict):
    """Show what's live in another translation (same verses)."""
    live = h.display.live
    if live is None or live.kind != "verse":
        raise CommandError("no verse on screen")
    slide = h.slide_for(live.ref, m["translation"], source=live.source or "operator", confidence=live.confidence)
    await h.display.show(slide)
    return {"slide": slide.to_dict()}


async def _search(h: ConsoleHub, m: dict):
    return await asyncio.get_running_loop().run_in_executor(None, h.searcher.search, m.get("q", ""), m.get("translation") or h.settings.translation or None)


async def _theme(h: ConsoleHub, m: dict):
    try:
        await h.display.set_theme(m.get("layout", "fullscreen"), m["theme"])
    except KeyError as exc:
        raise CommandError(str(exc)) from None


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
    "theme": _theme,
}
