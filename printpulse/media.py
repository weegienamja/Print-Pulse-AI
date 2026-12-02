"""Authenticated workspace media relay for live video and sliced files."""
import asyncio
import contextlib
import hmac
import time

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import identity, relay, transfers, print_watch, actions, specialist, measurements, slicing
from .camera_relay import CameraHub, CameraBusy


class Upload(BaseModel):
    name: str
    size: int
    review: bool = False


class Outcome(BaseModel):
    state: str


def authorized(headers):
    return hmac.compare_digest(headers.get("authorization","").encode(), b"Bearer "+relay.secret_file("collector"))


async def snapshot(hub,did):
    feed, viewer = hub.subscribe(did, snapshot=True)
    try:
        first=await asyncio.wait_for(viewer.read(),18)
        if not first:
            raise RuntimeError("Camera unavailable")
        data=bytearray(first)
        until=time.monotonic()+3
        while len(data)<1024*1024:
            remaining=until-time.monotonic()
            if remaining<=0:
                break
            try:
                block=await asyncio.wait_for(viewer.read(),remaining)
            except TimeoutError:
                break
            if not block:
                break
            data.extend(block)
    finally:
        hub.leave(feed,viewer)
    return await asyncio.to_thread(print_watch.jpeg_from_flv,bytes(data))


def routes(home,hub=None):
    router = APIRouter()
    hub = CameraHub() if hub is None else hub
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
    async def work(request: Request):
        nonlocal last_poll, last_cleanup
        b=specialist.bridge(home)
        b.heartbeat(request.headers)
        last_poll = time.monotonic()
        if last_poll-last_cleanup > 60:
            last_cleanup = last_poll
            await asyncio.to_thread(transfers.prune,home)
            await asyncio.to_thread(slicing.pending,home)
        return {"cameras":[{"id":k,"device":v.device} for k,v in hub.feeds.items() if not v.connected],
                "detections":[k for k,v in b.detections.items() if not v[1].done()],
                "nozzle":[{"id":k,"device":v[0]} for k,v in b.requests.items() if not v[1].done()],
                "slices":await asyncio.to_thread(slicing.pending,home) if request.headers.get("X-PrintPulse-Slicer")=="1" else [],
                "actions":await asyncio.to_thread(actions.pending,home),
                "files":await asyncio.to_thread(transfers.pending,home)}

    slicing.mount(router,home,auth)

    @router.get("/relay/media/detection/{key}",dependencies=auth)
    async def detector_image(key:str):
        from fastapi.responses import Response
        item=specialist.bridge(home).detections.get(key)
        if not item or item[1].done():
            raise HTTPException(404,"Inspection expired.")
        return Response(item[0],media_type="image/jpeg",headers={"Cache-Control":"no-store"})

    @router.post("/relay/media/detection/{key}",dependencies=auth)
    async def detector_result(key:str,body:dict[str,float]):
        confidence=body.get("confidence",-1)
        if not 0<=confidence<=1:
            raise HTTPException(422,"Invalid confidence.")
        item=specialist.bridge(home).detections.get(key)
        if not item or item[1].done():
            raise HTTPException(404,"Inspection expired.")
        item[1].set_result(confidence)
        return {"ok":True}

    @router.put("/relay/media/nozzle/{key}",dependencies=auth)
    async def nozzle_frame(key:str,request:Request):
        entry=specialist.bridge(home).requests.get(key)
        if not entry or entry[1].done():
            raise HTTPException(404,"Expired capture.")
        image=await asyncio.to_thread(measurements.jpeg,await measurements.body(request,1024**2),640)
        if not entry[1].done():
            entry[1].set_result(image)
        return {"ok":True}

    @router.post("/relay/media/actions/{key}/claim",dependencies=auth)
    def action_claim(key:int):
        return actions.claim(home,key)

    @router.post("/relay/media/actions/{key}/finish",dependencies=auth)
    def action_finish(key:int,body:Outcome):
        if body.state not in ("sent","unconfirmed","refused"):
            raise HTTPException(422,"Invalid command receipt.")
        with identity.database(home) as db:
            db.execute("UPDATE printer_actions SET state=? WHERE id=? AND state='claimed'",(body.state,key))
        return {"ok":True}

    @router.get("/api/media/{did}")
    async def status(did: str, request: Request):
        printer(request.app.state.monitor,did)
        return {"online":bool(last_poll and time.monotonic()-last_poll<18),
                "files":await asyncio.to_thread(transfers.listing,home,did)}

    @router.post("/api/media/{did}/files")
    async def upload(did: str, body: Upload, request: Request):
        printer(request.app.state.monitor,did)
        return await asyncio.to_thread(transfers.new,home,did,body.name,body.size,body.review)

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
        if not last_poll or time.monotonic()-last_poll>18:
            await ws.close(code=1013)
            return
        try:
            feed,viewer = hub.subscribe(did)
        except CameraBusy:
            await ws.close(code=1013)
            return
        token = ws.cookies.get(identity.COOKIE,"")
        checked = time.monotonic()
        try:
            await ws.accept()
            while True:
                block = await asyncio.wait_for(viewer.read(),22)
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
            hub.leave(feed,viewer)
            with contextlib.suppress(RuntimeError,WebSocketDisconnect,OSError):
                await ws.close()

    @router.websocket("/relay/media/camera/{key}")
    async def camera(ws: WebSocket,key: str):
        feed = hub.feeds.get(key)
        if not authorized(ws.headers) or feed is None or feed.connected:
            await ws.close(code=1008)
            return
        feed.connected=True
        try:
            await ws.accept()
            while key in hub.feeds:
                msg = await asyncio.wait_for(ws.receive(),18)
                block = msg.get("bytes")
                if not block or len(block)>65536:
                    break
                feed.push(block)
        except (WebSocketDisconnect,TimeoutError,OSError,ValueError):
            pass
        finally:
            hub.finish(feed)
            with contextlib.suppress(RuntimeError,WebSocketDisconnect,OSError):
                await ws.close()
    return router
