"""Authenticated workspace media relay. Each viewer gets a fresh FLV stream."""
import asyncio
import contextlib
import hmac
import secrets
import time
from dataclasses import dataclass, field

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import identity, relay, transfers, print_watch


class Upload(BaseModel):
    name: str
    size: int


class Outcome(BaseModel):
    state: str


@dataclass
class Viewer:
    device: str
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=4))
    connected: bool = False


def authorized(headers):
    return hmac.compare_digest(headers.get("authorization","").encode(), b"Bearer "+relay.secret_file("collector"))


async def snapshot(viewers,did):
    if len(viewers)>=4:
        raise RuntimeError("Camera busy")
    key=secrets.token_hex(20)
    viewer=Viewer(did)
    viewers[key]=viewer
    try:
        first=await asyncio.wait_for(viewer.queue.get(),18)
        if not first:
            raise RuntimeError("Camera unavailable")
        data=bytearray(first)
        until=time.monotonic()+3
        while len(data)<1024*1024:
            remaining=until-time.monotonic()
            if remaining<=0:
                break
            try:
                block=await asyncio.wait_for(viewer.queue.get(),remaining)
            except TimeoutError:
                break
            if not block:
                break
            data.extend(block)
    finally:
        viewers.pop(key,None)
    return await asyncio.to_thread(print_watch.jpeg_from_flv,bytes(data))


def routes(home,viewers=None):
    router = APIRouter()
    viewers = {} if viewers is None else viewers
    last_poll = 0.
    last_cleanup = 0.

    def printer(monitor, did):
        device = monitor.devices.get(did)
        if not device or device["source"] != "anycubic-lan" or not device["lan_ready"]:
            raise HTTPException(404, "Select a registered LAN printer.")

    def collector(req: Request):
        if not authorized(req.headers):
            raise HTTPException(401, "Collector authentication required.")

    auth = [Depends(collector)]

    @router.get("/relay/media/work", dependencies=auth)
    async def work():
        nonlocal last_poll, last_cleanup
        last_poll = time.monotonic()
        if last_poll-last_cleanup > 60:
            last_cleanup = last_poll
            await asyncio.to_thread(transfers.prune,home)
        return {"cameras":[{"id":k,"device":v.device} for k,v in viewers.items() if not v.connected],
                "files":await asyncio.to_thread(transfers.pending,home)}

    @router.get("/api/media/{did}")
    async def status(did: str, request: Request):
        printer(request.app.state.monitor,did)
        return {"online":bool(last_poll and time.monotonic()-last_poll<18),
                "files":await asyncio.to_thread(transfers.listing,home,did)}

    @router.post("/api/media/{did}/files")
    async def upload(did: str, body: Upload, request: Request):
        printer(request.app.state.monitor,did)
        return await asyncio.to_thread(transfers.new,home,did,body.name,body.size)

    @router.put("/api/media/uploads/{key}")
    async def chunk(key: str, offset: int, request: Request):
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415,"Binary chunk required.")
        data = bytearray()
        async for part in request.stream():
            if len(data)+len(part)>transfers.CHUNK:
                raise HTTPException(413,"Chunk is too large.")
            data.extend(part)
        return await asyncio.to_thread(transfers.append,home,key,offset,data)

    @router.post("/relay/media/files/{key}/claim", dependencies=auth)
    def claim(key: str):
        return transfers.claim(home,key)

    @router.get("/relay/media/files/{key}", dependencies=auth)
    def download(key: str):
        with identity.database(home) as db:
            if transfers.record(db,key)["state"] != "sending":
                raise HTTPException(409,"Transfer is not active.")
        return FileResponse(transfers.path_for(home,key),media_type="application/octet-stream",
                            headers={"Cache-Control":"no-store"})

    @router.post("/relay/media/files/{key}/finish", dependencies=auth)
    def finish(key: str, body: Outcome):
        transfers.finish(home,key,body.state)
        return {"state":body.state}

    @router.websocket("/ws/camera/{did}")
    async def watch(ws: WebSocket, did: str):
        try:
            printer(ws.app.state.monitor,did)
        except HTTPException:
            await ws.close(code=1008)
            return
        if len(viewers)>=3 or not last_poll or time.monotonic()-last_poll>18:
            await ws.close(code=1013)
            return
        key = secrets.token_hex(20)
        viewer = Viewer(did)
        viewers[key] = viewer
        token = ws.cookies.get(identity.COOKIE,"")
        checked = time.monotonic()
        try:
            await ws.accept()
            while True:
                block = await asyncio.wait_for(viewer.queue.get(),22)
                if block is None:
                    break
                if time.monotonic()-checked>10:
                    if not await asyncio.to_thread(identity.signed_in,home,token):
                        break
                    checked = time.monotonic()
                await asyncio.wait_for(ws.send_bytes(block),8)
        except (TimeoutError,WebSocketDisconnect,OSError):
            pass
        finally:
            viewers.pop(key,None)
            with contextlib.suppress(RuntimeError,WebSocketDisconnect,OSError):
                await ws.close()

    @router.websocket("/relay/media/camera/{key}")
    async def camera(ws: WebSocket,key: str):
        viewer = viewers.get(key)
        if not authorized(ws.headers) or viewer is None or viewer.connected:
            await ws.close(code=1008)
            return
        viewer.connected=True
        try:
            await ws.accept()
            while key in viewers:
                msg = await asyncio.wait_for(ws.receive(),18)
                block = msg.get("bytes")
                if not block or len(block)>65536:
                    break
                await asyncio.wait_for(viewer.queue.put(block),8)
        except (WebSocketDisconnect,TimeoutError,OSError):
            pass
        finally:
            if key in viewers:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(viewer.queue.put(None),1)
            with contextlib.suppress(RuntimeError,WebSocketDisconnect,OSError):
                await ws.close()
    return router
