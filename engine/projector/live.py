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
from projector.events import DetectedEvent
from projector.latency import Stage
from projector.pipeline import Pipeline


class Engine:
    def __init__(self, console: ConsoleHub, recognizer, loop: asyncio.AbstractEventLoop, detector: ReferenceDetector | None = None) -> None:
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

    # ------------------------------------------------------------ recognition thread
    def start(self, frames: Iterable[Frame]) -> None:
        self._thread = threading.Thread(target=self._run, args=(frames,), daemon=True, name="recognition")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _call(self, coro) -> None:
        asyncio.run_coroutine_threadsafe(coro, self.loop)

    def _run(self, frames: Iterable[Frame]) -> None:
        self._wall0_ns = time.perf_counter_ns()
        self._call(self.console.set_engine_status("listening"))
        try:
            for _ in self.pipeline.run(self._metered(frames)):
                pass
        except Exception as exc:  # input unplugged, model error...: tell the operator, keep the screens
            self._call(self.console.set_engine_status(f"stopped: {exc}"))
            return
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

    def _on_update(self, u) -> None:
        if u.words or u.kind == "partial":
            self._call(self.console.add_transcript(u.kind, u.text))
        if not self.console.settings.detection:
            return
        text = str(u.meta.get("corrected_text") or u.text)
        events = self.detector.update(text, u.kind, u.emitted_at, end_of_speech=bool(u.meta.get("end_of_speech")), corrected_books=bool(u.meta.get("corrections")))
        t_detect = time.perf_counter_ns()
        for ev in events:
            origin = self._wall0_ns + int(u.t1 * 1e9)  # when the words in this update ended
            self._call(self.handle(ev, origin, self._wall0_ns + int(u.emitted_at * 1e9), t_detect, heard=text))

    # ------------------------------------------------------------ on the loop
    async def handle(self, ev: DetectedEvent, origin_ns: int | None = None, asr_ns: int | None = None, detect_ns: int | None = None, heard: str = "") -> None:
        self.events.append(ev)
        live = self.hub.live
        replaces = ev.meta.get("replaces") if ev.meta else None
        updating_live = live is not None and replaces is not None and live.ref == replaces
        if not updating_live and not (ev.mode == "auto" and self.console.settings.auto):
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
