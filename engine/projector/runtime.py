"""Staying up for a whole service: supervisor, logging, keeping Windows awake.

    python -m projector supervise live --device "X32" ...   # restarts the engine if it crashes

The supervisor runs the engine as a child process. If it exits with an error it is
started again after a short pause (1, 2, 5, 10, 30 s...); if the operator closes it
normally (Ctrl+C / exit code 0) the supervisor stops too. With the saved state
(``projector.state``) the screens come back showing what was live.
"""

from __future__ import annotations

import logging
import logging.handlers
import subprocess
import sys
import time
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parents[2] / "data" / "logs"
BACKOFF = (1, 2, 5, 10, 30)
# exit codes that mean "the operator stopped it": normal exit, Ctrl+C (POSIX / Windows)
OPERATOR_STOP = {0, 130, -2, 0xC000013A, -1073741510}
log = logging.getLogger("projector")


def setup_logging(name: str = "engine") -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = LOG_DIR / f"{name}.log"
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger("projector")
    if not any(isinstance(h, logging.handlers.RotatingFileHandler) for h in root.handlers):
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    return path


class KeepAwake:
    """While a service runs, ask Windows not to sleep or switch the display off."""

    ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002

    def __enter__(self):
        if sys.platform == "win32":
            try:
                import ctypes

                ctypes.windll.kernel32.SetThreadExecutionState(self.ES_CONTINUOUS | self.ES_SYSTEM_REQUIRED | self.ES_DISPLAY_REQUIRED)
            except Exception:
                pass
        return self

    def __exit__(self, *exc):
        if sys.platform == "win32":
            try:
                import ctypes

                ctypes.windll.kernel32.SetThreadExecutionState(self.ES_CONTINUOUS)
            except Exception:
                pass
        return False


def supervise(args: list[str], max_restarts: int = 50, sleep=time.sleep) -> int:
    """Run ``python -m projector <args>`` and restart it when it crashes."""
    setup_logging("supervisor")
    restarts = 0
    while True:
        started = time.monotonic()
        log.info("starting engine: %s", " ".join(args))
        proc = None
        try:
            proc = subprocess.Popen([sys.executable, "-m", "projector", *args])
            code = proc.wait()
        except KeyboardInterrupt:
            if proc is not None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
            log.info("stopped by the operator")
            return 0
        if code in OPERATOR_STOP:
            log.info("engine closed by the operator (code %s)", code)
            return 0
        if time.monotonic() - started > 300:
            restarts = 0  # it ran fine for a while: start the backoff again
        if restarts >= max_restarts:
            log.error("engine keeps crashing (%d restarts): giving up", restarts)
            print(f"The engine keeps stopping (exit code {code}). See {LOG_DIR / 'engine.log'}", file=sys.stderr)
            return code
        wait = BACKOFF[min(restarts, len(BACKOFF) - 1)]
        restarts += 1
        log.warning("engine stopped with code %s; restarting in %s s (restart %d)", code, wait, restarts)
        print(f"engine stopped (code {code}); restarting in {wait} s ...", file=sys.stderr, flush=True)
        sleep(wait)
