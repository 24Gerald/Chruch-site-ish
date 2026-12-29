"""Display server CLI.

    python -m projector.display serve [--port 8765] [--host 127.0.0.1] [--token SECRET]
                                      [--obs ws://127.0.0.1:4455 --obs-password PW --obs-scene Scripture]
    python -m projector.display show JHN.3.16-18 [-t KJV]     # send to a running server
    python -m projector.display text "Welcome" "Service starts at 9am"
    python -m projector.display clear | undo | next | prev | blackout on|off | theme modern [--layout fullscreen]

Then open http://127.0.0.1:8765/display (fullscreen) or /display?layout=lower-third in OBS
(Browser Source, 1920x1080) or fullscreen in a browser on the projector screen.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def _post(base: str, path: str, body: dict, token: str = "") -> dict:
    req = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json", "X-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read() or b"{}") | {"status": exc.code}


def cmd_serve(args) -> int:
    from aiohttp import web

    from projector.display.obs import ObsAutomation, ObsClient
    from projector.display.server import make_app

    obs = None
    if args.obs:
        obs = (
            ObsClient(args.obs, args.obs_password or os.environ.get("OBS_PASSWORD")),
            ObsAutomation(show_scene=args.obs_scene or "", clear_scene=args.obs_clear_scene or "", overlay_scene=args.obs_overlay_scene or "", overlay_source=args.obs_overlay_source or ""),
        )
    app = make_app(token=args.token or "", obs=obs)
    print(f"display:   http://{args.host}:{args.port}/display   (lower third: /display?layout=lower-third)")
    web.run_app(app, host=args.host, port=args.port, print=None)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m projector.display")
    ap.add_argument("--url", default="http://127.0.0.1:8765", help="running server (for the control commands)")
    ap.add_argument("--token", default=os.environ.get("PROJECTOR_TOKEN", ""))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--obs", help="obs-websocket URL, e.g. ws://127.0.0.1:4455")
    s.add_argument("--obs-password")
    s.add_argument("--obs-scene", help="switch to this scene when something goes live")
    s.add_argument("--obs-clear-scene", help="switch to this scene on clear (default: the one before)")
    s.add_argument("--obs-overlay-scene")
    s.add_argument("--obs-overlay-source", help="show/hide this source instead of switching scenes")
    s.set_defaults(fn=cmd_serve)
    p = sub.add_parser("show")
    p.add_argument("ref")
    p.add_argument("-t", "--translation")
    p = sub.add_parser("text")
    p.add_argument("title")
    p.add_argument("text")
    for name in ("clear", "undo", "next", "prev"):
        sub.add_parser(name)
    p = sub.add_parser("blackout")
    p.add_argument("on", choices=["on", "off"])
    p = sub.add_parser("theme")
    p.add_argument("theme")
    p.add_argument("--layout", default="fullscreen")
    args = ap.parse_args(argv)
    if args.cmd == "serve":
        return cmd_serve(args)
    calls = {
        "show": lambda: ("/api/show", {"ref": args.ref, "translation": args.translation}),
        "text": lambda: ("/api/show_text", {"title": args.title, "text": args.text}),
        "clear": lambda: ("/api/clear", {}),
        "undo": lambda: ("/api/undo", {}),
        "next": lambda: ("/api/page", {"page": "next"}),
        "prev": lambda: ("/api/page", {"page": "prev"}),
        "blackout": lambda: ("/api/blackout", {"on": args.on == "on"}),
        "theme": lambda: ("/api/theme", {"layout": args.layout, "theme": args.theme}),
    }
    path, body = calls[args.cmd]()
    try:
        r = _post(args.url, path, body, args.token)
    except urllib.error.URLError as exc:
        print(f"can't reach the display server at {args.url}: {exc.reason}", file=sys.stderr)
        return 1
    print(json.dumps(r, ensure_ascii=False)[:400])
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
