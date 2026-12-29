"""The live engine: audio -> speech recognition -> reference detection -> screen.

Recognition runs in a background thread (Whisper blocks); detected references are
handed to the asyncio loop that runs the display hub.

* ``auto`` references go straight to the screen (if auto-projection is on).
* ``queue`` references wait in ``Engine.queue`` for the operator (console, Phase 5).
* An update to what's on screen (``meta["replaces"]`` = the live reference, e.g. a range
  grew or a translation was named) replaces it in place.

End-to-end latency per shown slide is traced from the end of the recognised words to
the display's paint confirmation (``asr_* -> detect -> display_push -> display_ack``).
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Iterable

from projector.audio import Frame
from projector.bible.store import BibleStore
from projector.detect.detector import ReferenceDetector
from projector.display.hub import DisplayHub
from projector.display.slides import passage_slide
from projector.events import DetectedEvent
from projector.latency import Stage
from projector.pipeline import Pipeline


@dataclass
class QueueItem:
    event: DetectedEvent
    display: str
    at: float = field(default_factory=time.time)


class Engine:
    def __init__(
        self,
        hub: DisplayHub,
        bible: BibleStore,
        recognizer,
        loop: asyncio.AbstractEventLoop,
        detector: ReferenceDetector | None = None,
        auto: bool = True,
        default_translation: str | None = None,
    ) -> None:
        self.hub = hub
        self.bible = bible
        self.loop = loop
        self.detector = detector or ReferenceDetector()
        self.pipeline = Pipeline(recognizer, recorder=hub.recorder, simulate=False, on_update=self._on_update)
        self.auto = auto
        self.default_translation = default_translation
        self.queue: deque[QueueItem] = deque(maxlen=50)
        self.transcript: deque[str] = deque(maxlen=200)
        self.events: list[DetectedEvent] = []
        self._wall0_ns = 0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # ------------------------------------------------------------ recognition thread
    def start(self, frames: Iterable[Frame]) -> None:
        self._thread = threading.Thread(target=self._run, args=(frames,), daemon=True, name="recognition")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self, frames: Iterable[Frame]) -> None:
        self._wall0_ns = time.perf_counter_ns()
        for _ in self.pipeline.run(self._until_stopped(frames)):
            pass

    def _until_stopped(self, frames: Iterable[Frame]):
        for f in frames:
            if self._stop.is_set():
                return
            yield f

    def _on_update(self, u) -> None:
        if u.kind == "final" and u.words:
            self.transcript.append(u.text)
        text = str(u.meta.get("corrected_text") or u.text)
        events = self.detector.update(text, u.kind, u.emitted_at, end_of_speech=bool(u.meta.get("end_of_speech")), corrected_books=bool(u.meta.get("corrections")))
        t_detect = time.perf_counter_ns()
        for ev in events:
            # Origin: when the words in this update ended (wall clock).
            origin = self._wall0_ns + int(u.t1 * 1e9)
            asyncio.run_coroutine_threadsafe(self.handle(ev, origin, self._wall0_ns + int(u.emitted_at * 1e9), t_detect), self.loop)

    # ------------------------------------------------------------ on the loop
    async def handle(self, ev: DetectedEvent, origin_ns: int | None = None, asr_ns: int | None = None, detect_ns: int | None = None) -> None:
        self.events.append(ev)
        live = self.hub.live
        replaces = ev.meta.get("replaces") if ev.meta else None
        updating_live = live is not None and replaces is not None and live.ref == replaces
        if not updating_live and not (ev.mode == "auto" and self.auto):
            self.queue.append(QueueItem(ev, str(ev.meta.get("display", ev.ref))))
            return
        translation, _ = self.bible.resolve(ev.translation or self.default_translation)
        passage = self.bible.get(ev.ref, translation)
        if not passage.found:
            return
        slide = passage_slide(passage, self.bible.meta(translation), ev.translation)
        trace = self.hub.recorder.start(f"live-{slide.id}", kind="verse", origin_ns=origin_ns)
        if asr_ns:
            trace.mark(Stage.ASR_FINAL, at_ns=asr_ns)
        if detect_ns:
            trace.mark(Stage.DETECT, at_ns=detect_ns)
        trace.mark(Stage.LOOKUP)
        trace.meta = {"ref": ev.ref, "confidence": ev.confidence, "source": ev.meta.get("source")}
        await self.hub.show(slide, trace)
