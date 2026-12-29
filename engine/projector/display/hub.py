"""The display hub: what is live, and every screen showing it.

Any number of display pages connect over WebSocket (main screen, lower-third for
the stream, a stage monitor...). The hub:

* pushes each change to all of them at once (``show``, ``clear``, ``blackout``, ``page``);
* sends the full current state to a page when it connects, so a page that reloads
  (OBS restarted, cable unplugged) comes back showing the right thing;
* records how long each page took to draw (``display_push`` -> ``display_ack``);
* keeps a short history so the operator can undo.

All methods run on the asyncio loop; the engine's recognition thread hands work to
it with ``asyncio.run_coroutine_threadsafe``.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from projector.display.slides import Slide
from projector.display.themes import load_themes
from projector.latency import LatencyRecorder, Stage, Trace


@dataclass
class _Client:
    ws: Any  # aiohttp WebSocketResponse (or a test double with send_str)
    layout: str = "fullscreen"
    name: str = ""
    width: int = 0
    height: int = 0
    connected_at: float = field(default_factory=time.time)
    last_ack: dict = field(default_factory=dict)
    preview: bool = False


class DisplayHub:
    def __init__(self, themes: dict[str, dict] | None = None, recorder: LatencyRecorder | None = None, history: int = 50) -> None:
        self.themes = themes or load_themes()
        self.layout_themes = {"fullscreen": "classic", "lower-third": "lower-third"}
        self.recorder = recorder or LatencyRecorder()
        self.clients: list[_Client] = []
        self.live: Slide | None = None
        self.preview: Slide | None = None  # what the operator is looking at before it goes live
        self.blackout = False
        self.page = 0
        self.history: deque[Slide] = deque(maxlen=history)
        self._traces: dict[int, Trace] = {}
        self.listeners: list[Callable[[dict], Awaitable[None] | None]] = []  # console, OBS automation...
        self._tasks: set[asyncio.Future] = set()

    # ------------------------------------------------------------ state
    def state(self) -> dict:
        return {
            "type": "state",
            "slide": self.live.to_dict() if self.live else None,
            "preview": self.preview.to_dict() if self.preview else None,
            "blackout": self.blackout,
            "page": self.page,
            "themes": self.themes,
            "layout_themes": self.layout_themes,
        }

    def status(self) -> dict:
        return {
            "live": self.live.to_dict() if self.live else None,
            "blackout": self.blackout,
            "page": self.page,
            "displays": [
                {"layout": c.layout, "name": c.name, "size": [c.width, c.height], "last_ack": c.last_ack, "preview": c.preview} for c in self.clients
            ],
            "history": [s.title for s in list(self.history)[-10:]],
        }

    # ------------------------------------------------------------ clients
    async def add_client(self, ws, hello: dict) -> _Client:
        c = _Client(ws, hello.get("layout", "fullscreen"), hello.get("name", ""), int(hello.get("w", 0)), int(hello.get("h", 0)), preview=bool(hello.get("preview")))
        self.clients.append(c)
        await self._send(c, self.state())
        return c

    def remove_client(self, c: _Client) -> None:
        if c in self.clients:
            self.clients.remove(c)

    def on_client_message(self, c: _Client, msg: dict) -> None:
        if msg.get("type") == "ack":
            c.last_ack = {k: msg.get(k) for k in ("id", "page", "pages", "font_vh")}
            tr = self._traces.pop(int(msg.get("id", -1)), None)
            if tr:
                tr.mark(Stage.DISPLAY_ACK)
                tr.meta["layout"] = c.layout
                self.recorder.finish(tr)

    async def _send(self, c: _Client, msg: dict) -> bool:
        try:
            await c.ws.send_str(json.dumps(msg))
            return True
        except Exception:  # page went away mid-send
            self.remove_client(c)
            return False

    async def _broadcast(self, msg: dict) -> None:
        await asyncio.gather(*(self._send(c, msg) for c in list(self.clients)))
        for fn in self.listeners:  # OBS, console...: in the background, never delaying the screens
            r = fn(msg)
            if asyncio.iscoroutine(r):
                task = asyncio.ensure_future(r)
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------------ actions
    async def show(self, slide: Slide, trace: Trace | None = None) -> Slide:
        if self.live is not None:
            self.history.append(self.live)
        self.live, self.page = slide, 0
        if trace is None:
            trace = self.recorder.start(f"slide-{slide.id}", kind=slide.kind)
        self._traces[slide.id] = trace
        if len(self._traces) > 200:
            self._traces.pop(next(iter(self._traces)))
        await self._broadcast({"type": "show", "slide": slide.to_dict()})
        trace.mark(Stage.DISPLAY_PUSH)
        if not self.clients:  # nobody to ack: still record the push
            self.recorder.finish(self._traces.pop(slide.id))
        return slide

    async def set_preview(self, slide: Slide | None) -> None:
        """Only preview screens (``/display?preview=1``, in the console) draw this."""
        self.preview = slide
        await self._broadcast({"type": "preview", "slide": slide.to_dict() if slide else None})

    async def take_preview(self, source: str = "operator") -> Slide | None:
        """Put the preview on the live screens."""
        if self.preview is None:
            return None
        slide = self.preview
        slide.source = source
        await self.set_preview(None)  # taken: a second "go live" can't send it again
        await self.show(slide)
        return slide

    async def clear(self) -> None:
        if self.live is not None:
            self.history.append(self.live)
        self.live, self.page = None, 0
        await self._broadcast({"type": "clear"})

    async def set_blackout(self, on: bool) -> None:
        self.blackout = on
        await self._broadcast({"type": "blackout", "on": on})

    async def set_page(self, page: int | str) -> None:
        """``page``: a number, or "next" / "prev". Pages are counted by each display."""
        if page == "next":
            self.page += 1
        elif page == "prev":
            self.page = max(0, self.page - 1)
        else:
            self.page = max(0, int(page))
        await self._broadcast({"type": "page", "page": self.page})

    async def undo(self) -> Slide | None:
        """Go back to what was on screen before the last change."""
        if not self.history:
            await self.clear()
            return None
        prev = self.history.pop()
        self.live, self.page = prev, 0
        await self._broadcast({"type": "show", "slide": prev.to_dict()})
        return prev

    async def set_theme(self, layout: str, theme: str) -> None:
        if theme not in self.themes:
            raise KeyError(f"unknown theme {theme!r}; have {sorted(self.themes)}")
        self.layout_themes[layout] = theme
        await self._broadcast({"type": "theme", "layout_themes": self.layout_themes, "themes": self.themes})
