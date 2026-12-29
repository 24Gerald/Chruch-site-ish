"""The live engine: audio -> speech recognition -> reference detection -> screen / console.

Recognition runs in a background thread (Whisper blocks); everything it produces is
handed to the asyncio loop that runs the display and console hubs.

* Transcript updates go to the console.
* ``auto`` references go straight to the screen when auto-projection is on.
* Everything else (``queue``) goes to the console's queue for the operator.
* An update to what's on screen (``meta["replaces"]`` = the live reference: a range grew,
  a translation was named) replaces it in place.
* Detection can be switched off from the console (e.g. during worship); the
  transcript keeps flowing.

End-to-end latency per shown slide is traced from the end of the recognised words to
the display's paint confirmation (``asr -> detect -> lookup -> display_push -> display_ack``).
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Iterable

from projector.audio import Frame, rms_dbfs
from projector.console.hub import CommandError, ConsoleHub
from projector.detect.detector import ReferenceDetector
from projector.detect.songs import SongDetector
from projector.events import DetectedEvent
from projector.latency import Stage
from projector.pipeline import Pipeline


class Engine:
    def __init__(self, console: ConsoleHub, recognizer, loop: asyncio.AbstractEventLoop, detector: ReferenceDetector | None = None, record_dir=None, suggester=None) -> None:
        self.console = console
        self.hub = console.display
        self.loop = loop
        self.detector = detector or ReferenceDetector()
        self.pipeline = Pipeline(recognizer, recorder=self.hub.recorder, simulate=False, on_update=self._on_update)
        self.events: list[DetectedEvent] = []
        self._wall0_ns = 0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._last_level = 0.0
        self.record_dir = record_dir  # if set: transcript.jsonl + detections.jsonl for the test corpus
        self.songs = SongDetector(list(console.songs.songs.values()), lines_per_slide=console.settings.song_lines)
        # Suggestions run on their own thread so meaning search never delays speech recognition.
        from concurrent.futures import ThreadPoolExecutor

        self.suggester = suggester
        self._suggest_pool = ThreadPoolExecutor(1, thread_name_prefix="suggest")
        self._own_page: int | None = None
        self.hub.listeners.append(self._on_display)

    # ------------------------------------------------------------ recognition thread
    def start(self, frames) -> None:
        """``frames``: frames to process, or a function returning them (a live input), which is
        called again to reopen the input if it fails (USB interface unplugged, driver reset)."""
        self._thread = threading.Thread(target=self._run, args=(frames,), daemon=True, name="recognition")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _call(self, coro) -> None:
        asyncio.run_coroutine_threadsafe(coro, self.loop)

    def _run(self, frames) -> None:
        import logging

        log = logging.getLogger("projector.engine")
        self._wall0_ns = time.perf_counter_ns()
        reopen = callable(frames)
        attempt = 0
        while not self._stop.is_set():
            try:
                source = frames() if reopen else frames
                self._call(self.console.set_engine_status("listening"))
                attempt = 0
                for _ in self.pipeline.run(self._metered(source)):
                    pass
                if not reopen:
                    break  # a recording: finished
            except Exception as exc:  # input unplugged, driver error...: tell the operator, keep the screens
                log.warning("input stopped: %s", exc)
                if not reopen:
                    self._call(self.console.set_engine_status(f"stopped: {exc}"))
                    return
                attempt += 1
                wait = min(3 * attempt, 15)
                self._call(self.console.set_engine_status(f"input lost ({exc.__class__.__name__}): retrying in {wait} s"))
                self._stop.wait(wait)
        self._call(self.console.set_engine_status("stopped"))

    def _metered(self, frames: Iterable[Frame]):
        for f in frames:
            if self._stop.is_set():
                return
            now = time.monotonic()
            if now - self._last_level > 0.1:
                self._last_level = now
                self._call(self.console.set_level(rms_dbfs(f.samples), self.pipeline.gate.speaking))
            yield f

    def _write(self, name: str, row: dict) -> None:
        import json

        with (self.record_dir / name).open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def _on_update(self, u) -> None:
        if u.words or u.kind == "partial":
            self._call(self.console.add_transcript(u.kind, u.text))
        if self.record_dir is not None and u.kind == "final" and u.words:
            self._write("transcript.jsonl", {"t0": round(u.t0, 3), "t1": round(u.t1, 3), "text": u.text, "end_of_speech": bool(u.meta.get("end_of_speech"))})
        text = str(u.meta.get("corrected_text") or u.text)
        events = []
        if self.console.settings.follow:
            events += self.songs.update(u.text, u.kind, u.emitted_at)
        if self.console.settings.detection:
            events += self.detector.update(text, u.kind, u.emitted_at, end_of_speech=bool(u.meta.get("end_of_speech")), corrected_books=bool(u.meta.get("corrections")))
        t_detect = time.perf_counter_ns()
        if self.suggester is not None and self.console.settings.suggest and self.console.settings.detection and u.kind == "final":
            self._suggest_pool.submit(self._run_suggester, u.text, u.emitted_at, bool(u.meta.get("end_of_speech")))
        for ev in events:
            if self.record_dir is not None:
                self._write("detections.jsonl", {"t": round(u.t1, 3), "ref": ev.ref, "mode": ev.mode, "confidence": ev.confidence, "translation": ev.translation, "replaces": ev.meta.get("replaces"), "heard": text})
            origin = self._wall0_ns + int(u.t1 * 1e9)  # when the words in this update ended
            self._call(self.handle(ev, origin, self._wall0_ns + int(u.emitted_at * 1e9), t_detect, heard=text))

    # ------------------------------------------------------------ on the loop
    def _run_suggester(self, text: str, t: float, end_of_speech: bool) -> None:
        try:
            for ev in self.suggester.update(text, "final", t, end_of_speech):
                self._call(self.console.add_suggestion(ev))
        except Exception as exc:  # never let suggestions take the engine down
            self._call(self.console.set_engine_status(f"listening (suggestions paused: {exc.__class__.__name__})"))

    # ------------------------------------------------------------ songs
    def _on_display(self, msg: dict) -> None:
        """Keep the song follower in step with what the operator does."""
        kind = msg.get("type")
        if kind == "show" and self.suggester is not None and msg["slide"].get("kind") == "verse":
            self.suggester.note_shown(msg["slide"]["ref"], time.perf_counter() - self._wall0_ns / 1e9 if self._wall0_ns else 0.0)
        if kind == "show":
            s = msg["slide"]
            if s.get("kind") == "song" and str(s.get("ref", "")).startswith("song:"):
                sid = s["ref"][5:]
                if self.songs.song is not None and self.songs.song.id == sid and self.songs.page > 0:
                    # Taken live from the queue while it was being sung: jump to where the singing is.
                    self._own_page = self.songs.page
                    asyncio.ensure_future(self.hub.set_page(self.songs.page))
                elif sid in self.songs.library:
                    self.songs.set_song(sid, 0)
            else:
                self.songs.stop()
        elif kind == "clear":
            self.songs.stop()
        elif kind == "page" and self.hub.live is not None and self.hub.live.kind == "song":
            if msg.get("page") != self._own_page:  # the operator moved it: follow on from there
                self.songs.set_page(int(msg.get("page", 0)))
            self._own_page = None

    async def _song_event(self, ev: DetectedEvent, heard: str) -> None:
        live = self.hub.live
        if ev.type == "song":
            if live is not None and live.ref == ev.ref:
                return  # already on screen
            await self.console.add_to_queue(ev, heard)
        elif ev.type == "song_line":
            sid = ev.ref.split("#")[0]
            if live is not None and live.ref == sid and self.console.settings.follow:
                page = int(ev.meta.get("page", 0))
                if page != self.hub.page:
                    self._own_page = page
                    await self.hub.set_page(page)

    async def handle(self, ev: DetectedEvent, origin_ns: int | None = None, asr_ns: int | None = None, detect_ns: int | None = None, heard: str = "") -> None:
        self.events.append(ev)
        if ev.type in ("song", "song_line"):
            await self._song_event(ev, heard)
            return
        live = self.hub.live
        replaces = ev.meta.get("replaces") if ev.meta else None
        updating_live = live is not None and replaces is not None and live.ref == replaces
        song_live = live is not None and live.kind == "song"  # songs quote scripture: never auto-project over them
        if not updating_live and not (ev.mode == "auto" and self.console.settings.auto and not song_live):
            await self.console.add_to_queue(ev, heard)
            return
        try:
            slide = self.console.slide_for(ev.ref, ev.translation, source="auto", confidence=ev.confidence)
        except CommandError:
            return
        if updating_live and live is not None and (live.ref, live.translation) == (slide.ref, slide.translation):
            return  # e.g. "in the NIV" when the NIV isn't installed: the screen wouldn't change
        trace = self.hub.recorder.start(f"live-{slide.id}", kind="verse", origin_ns=origin_ns)
        if asr_ns:
            trace.mark(Stage.ASR_FINAL, at_ns=asr_ns)
        if detect_ns:
            trace.mark(Stage.DETECT, at_ns=detect_ns)
        trace.mark(Stage.LOOKUP)
        trace.meta = {"ref": ev.ref, "confidence": ev.confidence, "source": ev.meta.get("source")}
        await self.hub.show(slide, trace)
