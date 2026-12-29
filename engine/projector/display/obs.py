"""Minimal obs-websocket v5 client (OBS Studio 28+ has the server built in: Tools > WebSocket Server Settings).

Used to switch scenes or show/hide the scripture overlay when something goes live.
It never blocks the display: if OBS isn't running or the password is wrong, the
error is recorded in ``status`` and the hub carries on; it reconnects in the background.

Protocol: https://github.com/obsproject/obs-websocket/blob/master/docs/generated/protocol.md
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import itertools
from dataclasses import dataclass, field

import aiohttp

OP_HELLO, OP_IDENTIFY, OP_IDENTIFIED, OP_REQUEST, OP_RESPONSE = 0, 1, 2, 6, 7


def auth_string(password: str, salt: str, challenge: str) -> str:
    secret = base64.b64encode(hashlib.sha256((password + salt).encode()).digest()).decode()
    return base64.b64encode(hashlib.sha256((secret + challenge).encode()).digest()).decode()


class ObsError(RuntimeError):
    pass


class ObsClient:
    def __init__(self, url: str = "ws://127.0.0.1:4455", password: str | None = None, timeout_s: float = 3.0) -> None:
        self.url = url
        self.password = password
        self.timeout_s = timeout_s
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self._ids = itertools.count(1)
        self._reader: asyncio.Task | None = None
        self.status = "not connected"

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def connect(self) -> None:
        self._session = self._session or aiohttp.ClientSession()
        try:
            # Bounded: an unreachable OBS PC on the network can otherwise hang a connect for minutes.
            self._ws = await asyncio.wait_for(
                self._session.ws_connect(self.url, protocols=("obswebsocket.json",), timeout=aiohttp.ClientWSTimeout(ws_close=self.timeout_s)),
                self.timeout_s,
            )
            hello = await asyncio.wait_for(self._ws.receive_json(), self.timeout_s)
            if hello.get("op") != OP_HELLO:
                raise ObsError(f"unexpected first message: {hello}")
            ident: dict = {"rpcVersion": 1, "eventSubscriptions": 0}
            auth = hello["d"].get("authentication")
            if auth:
                if not self.password:
                    raise ObsError("OBS asks for a password (Tools > WebSocket Server Settings)")
                ident["authentication"] = auth_string(self.password, auth["salt"], auth["challenge"])
            await self._ws.send_json({"op": OP_IDENTIFY, "d": ident})
            msg = await asyncio.wait_for(self._ws.receive(), self.timeout_s)
            if msg.type != aiohttp.WSMsgType.TEXT or msg.json().get("op") != OP_IDENTIFIED:
                raise ObsError("OBS refused the connection (wrong password?)")
        except (OSError, asyncio.TimeoutError, aiohttp.ClientError) as exc:
            self.status = f"can't reach OBS at {self.url}: {exc.__class__.__name__}"
            await self._drop()
            raise ObsError(self.status) from exc
        except ObsError as exc:
            self.status = str(exc)
            await self._drop()
            raise
        self.status = "connected"
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        assert self._ws is not None
        async for msg in self._ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            data = msg.json()
            if data.get("op") == OP_RESPONSE:
                fut = self._pending.pop(data["d"]["requestId"], None)
                if fut and not fut.done():
                    fut.set_result(data["d"])
        self.status = "disconnected"
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(ObsError("OBS disconnected"))
        self._pending.clear()

    async def _drop(self) -> None:
        if self._ws is not None:
            await self._ws.close()
        self._ws = None

    async def close(self) -> None:
        await self._drop()
        if self._reader:
            self._reader.cancel()
        if self._session:
            await self._session.close()
            self._session = None

    async def request(self, request_type: str, data: dict | None = None) -> dict:
        if not self.connected:
            await self.connect()
        rid = str(next(self._ids))
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        await self._ws.send_json({"op": OP_REQUEST, "d": {"requestType": request_type, "requestId": rid, "requestData": data or {}}})  # type: ignore[union-attr]
        resp = await asyncio.wait_for(fut, self.timeout_s)
        st = resp.get("requestStatus", {})
        if not st.get("result"):
            raise ObsError(f"{request_type} failed: {st.get('comment') or st.get('code')}")
        return resp.get("responseData") or {}

    # ------------------------------------------------------------ helpers
    async def scenes(self) -> list[str]:
        r = await self.request("GetSceneList")
        return [s["sceneName"] for s in r.get("scenes", [])]

    async def current_scene(self) -> str:
        return (await self.request("GetCurrentProgramScene"))["currentProgramSceneName"]

    async def set_scene(self, name: str) -> None:
        await self.request("SetCurrentProgramScene", {"sceneName": name})

    async def set_source_visible(self, scene: str, source: str, visible: bool) -> None:
        item = await self.request("GetSceneItemId", {"sceneName": scene, "sourceName": source})
        await self.request("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": item["sceneItemId"], "sceneItemEnabled": visible})


@dataclass
class ObsAutomation:
    """What to do in OBS when something goes live / is cleared. Leave a field empty to skip it.

    * Scene mode: ``show_scene="Scripture"`` switches to that scene on show, and back to
      the scene that was live before on clear (or ``clear_scene`` if set).
    * Overlay mode: ``overlay_scene="Main", overlay_source="Scripture overlay"`` shows /
      hides that source instead, so the camera shot stays put.
    """

    show_scene: str = ""
    clear_scene: str = ""
    overlay_scene: str = ""
    overlay_source: str = ""
    errors: list[str] = field(default_factory=list)
    _previous: str = ""

    async def __call__(self, obs: ObsClient, msg: dict) -> None:
        kind = msg.get("type")
        try:
            if kind == "show":
                if self.overlay_source:
                    await obs.set_source_visible(self.overlay_scene, self.overlay_source, True)
                if self.show_scene:
                    cur = await obs.current_scene()
                    if cur != self.show_scene:
                        self._previous = cur
                        await obs.set_scene(self.show_scene)
            elif kind == "clear" or (kind == "blackout" and msg.get("on")):
                if self.overlay_source:
                    await obs.set_source_visible(self.overlay_scene, self.overlay_source, False)
                back = self.clear_scene or self._previous
                if self.show_scene and back:
                    await obs.set_scene(back)
        except ObsError as exc:
            self.errors.append(str(exc))
            del self.errors[:-20]
