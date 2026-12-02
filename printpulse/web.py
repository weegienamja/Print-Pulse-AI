import asyncio
import csv
import io
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .adapters import ConnectionIssue, discover, private_host, probe
from .service import Monitor
from .storage import Store, data_root
from . import identity, capacity, retrieval, relay
from . import media, media_worker, print_watch, print_runs, workshop, specialist
from .workspace import PUBLIC_API, routes

LOCAL = {"127.0.0.1", "localhost"}
class LocalAccess:
    def __init__(self, app, home, mobile_host=None):
        self.app = app
        self.home = home
        self.mobile_host = mobile_host
        self.public_host = os.environ.get("PRINTPULSE_PUBLIC_HOST")

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = dict(scope["headers"])
            host = headers.get(b"host", b"").decode("latin1").lower()
            origin = headers.get(b"origin")
            try:
                parsed = urlsplit("//" + host)
                scheme = scope["scheme"]
                secure = scheme in ("https","wss")
                valid = (parsed.hostname in LOCAL if not secure else bool(self.mobile_host and parsed.hostname == self.mobile_host))
                if self.public_host:
                    valid = secure and host == self.public_host
                valid = valid and host == parsed.hostname + (f":{parsed.port}" if parsed.port else "")
            except ValueError:
                valid = False
            if origin:
                valid = valid and origin.decode("latin1") == ("https://" if secure else "http://") + host
            if not valid:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await JSONResponse({"detail": "Local access only"}, 403)(scope, receive, send)
                return
            path = scope["path"]
            if self.public_host and (path in {"/api/discover","/api/probe","/api/demo"} or (scope.get("method")=="POST" and path.startswith("/api/printers"))):
                await JSONResponse({"detail":"Manage the printer connection on the home collector."},409)(scope,receive,send)
                return
            if (path.startswith("/api/") or (scope["type"]=="websocket" and not path.startswith("/relay/media/camera/"))) and path not in PUBLIC_API:
                token = identity.cookie_value(headers.get(b"cookie",b"").decode("latin1"))
                if not await asyncio.to_thread(identity.signed_in, self.home, token):
                    if scope["type"]=="websocket":
                        await send({"type":"websocket.close","code":1008})
                    else:
                        await JSONResponse({"detail":"Sign in to your workspace."},401)(scope,receive,send)
                    return
            if scope["type"]=="http" and scope["method"]=="POST" and path.startswith(("/api/workspace/","/api/ai/","/api/assistant","/api/storage/","/api/knowledge/")) and not self.public_host and (self.home/"collector.dpapi").is_file():
                await JSONResponse({"detail":"Open the online workspace to update shared settings and notes."},409)(scope,receive,send)
                return
            if scope["type"]=="http" and scope["method"]=="POST" and path.startswith("/api/"):
                if headers.get(b"content-type",b"").split(b";")[0].strip()!=b"application/json":
                    await JSONResponse({"detail":"JSON body required."},415)(scope,receive,send)
                    return
            if scope["type"]=="http":
                downstream=send
                async def send(message):
                    if message["type"]=="http.response.start":
                        message["headers"]=list(message.get("headers",[]))+[(b"x-content-type-options",b"nosniff"),(b"x-frame-options",b"DENY"),(b"referrer-policy",b"no-referrer")]
                        if path.startswith("/api/"):
                            message["headers"].append((b"cache-control",b"no-store"))
                    await downstream(message)
        await self.app(scope, receive, send)


class HostInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = Field(max_length=15)
    @field_validator("host")
    @classmethod
    def validate_host(cls, value):
        return private_host(value)

class Registration(HostInput):
    poll: int = Field(default=10, ge=5, le=300)
    retention: int = Field(default=30, ge=1, le=365)

def make_app(home=None, frontend=None, mobile_host=None):
    home = Path(home or data_root())
    meter = capacity.CapacityMonitor(home)
    camera_hub = media.CameraHub()
    @asynccontextmanager
    async def lifespan(app):
        store = Store(home / "telemetry.sqlite3")
        monitor = Monitor(store)
        app.state.monitor = monitor
        await asyncio.to_thread(retrieval.prepare, home)
        monitor.home = home
        config = None if relay.hosted() else relay.pairing(home)
        app.state.cloud = {"url":config["url"] if config else None,"ready":False}
        relay_task = None
        media_task = None
        camera_task = None
        if relay.hosted():
            relay.reload_monitor(monitor)
            camera_task=asyncio.create_task(specialist.run(home,lambda did:media.snapshot(camera_hub,did)))
            media_task=asyncio.create_task(print_watch.run(home,lambda did:media.snapshot(camera_hub,did)))
            relay_task=asyncio.create_task(relay.hosted_watch(monitor))
        else:
            await monitor.start()
            if config:
                media_task=asyncio.create_task(media_worker.run(config,monitor))
                relay_task=asyncio.create_task(relay.send_loop(home,monitor,config,app.state.cloud))
        index_task=asyncio.create_task(print_runs.run(home))
        capacity_task = asyncio.create_task(meter.poll())
        try:
            yield
        finally:
            if camera_task:
                camera_task.cancel()
                await asyncio.gather(camera_task,return_exceptions=True)
            if media_task:
                media_task.cancel()
                await asyncio.gather(media_task,return_exceptions=True)
            if relay_task:
                relay_task.cancel()
                await asyncio.gather(relay_task,return_exceptions=True)
            index_task.cancel()
            await asyncio.gather(index_task,return_exceptions=True)
            capacity_task.cancel()
            await asyncio.gather(capacity_task, return_exceptions=True)
            await monitor.stop()
            store.engine.dispose()

    app = FastAPI(title="PrintPulse AI", version="1.8.0", lifespan=lifespan, docs_url=None,
                  redoc_url=None, openapi_url=None)
    app.add_middleware(LocalAccess, home=home, mobile_host=mobile_host)
    app.include_router(routes(home,mobile_host))
    app.include_router(capacity.routes(meter))
    app.include_router(workshop.routes(home))
    from . import library
    app.include_router(library.routes(home))
    if relay.hosted():
        app.include_router(relay.routes(home))
        app.include_router(media.routes(home,camera_hub))
        app.include_router(print_watch.routes(home))

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_, exc):
        return JSONResponse({"detail":"Check the form values and try again."},422)

    def device(request, did):
        mon = request.app.state.monitor
        if did not in mon.devices:
            raise HTTPException(404, "Unknown printer")
        return mon, mon.devices[did]

    @app.exception_handler(ConnectionIssue)
    async def failed_probe(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.get("/api/health")
    def health():
        return {"service": "PrintPulse AI", "version": "1.8.0", "access": "account"}

    @app.post("/api/discover")
    async def discovery():
        return await discover()

    @app.post("/api/probe")
    async def test_connection(body: HostInput):
        return (await probe(body.host)).public()

    @app.get("/api/printers")
    async def printers(request: Request):
        m = request.app.state.monitor
        return [m.public(d) for d in m.devices.values()]

    @app.post("/api/printers")
    async def register(body: Registration, request: Request):
        info = await probe(body.host)
        m = request.app.state.monitor
        async with m.lock:
            d = await asyncio.to_thread(m.store.register, info.identity, info.name, "anycubic-lan",
                                        info.host, body.poll, body.retention, info.mode == "lan")
            await m.watch(d)
        return m.public(d)

    @app.post("/api/printers/{did}/connect")
    async def resume(did: str, request: Request):
        m, saved = device(request, did)
        if saved["source"] != "anycubic-lan":
            raise HTTPException(422, "Select a stock LAN printer.")
        try:
            info = await probe(saved["host"])
        except ConnectionIssue:
            if saved["lan_ready"]:
                raise
            async with m.lock:
                pending = await asyncio.to_thread(m.store.request_lan, did)
                await m.watch(pending)
            return m.public(pending)
        if info.identity != saved["identity"]:
            raise HTTPException(409, "A different device answered at the saved printer address.")
        if info.mode != "lan":
            raise HTTPException(409, "The printer still reports cloud mode. Turn on LAN mode at its panel first.")
        async with m.lock:
            d = await asyncio.to_thread(m.store.register, info.identity, saved["name"], saved["source"],
                                        saved["host"], saved["poll"], saved["retention"], True)
            await m.watch(d)
        return m.public(d)

    @app.post("/api/demo")
    async def demo(request: Request):
        m = request.app.state.monitor
        async with m.lock:
            d = await asyncio.to_thread(m.store.register, "demo:bench", "Demonstration printer",
                                        "demo", None, 5, 1)
            await m.watch(d)
        return m.public(d)

    @app.get("/api/printers/{did}/overview")
    async def overview(did: str, request: Request):
        m, d = device(request, did)
        public = m.public(d)
        data = await asyncio.to_thread(m.store.view, d, public["connection"])
        return {"printer": public, **data}

    @app.get("/api/printers/{did}/history")
    async def history(did: str, request: Request, minutes: int = Query(60, ge=1, le=10080),
                      metrics: str = Query("nozzle,bed,nozzle_target,bed_target", max_length=500),
                      limit: int = Query(4000, ge=1, le=20000)):
        m, d = device(request, did)
        keys = [s.strip() for s in metrics.split(",") if s.strip()]
        return await asyncio.to_thread(m.store.history, did, d["source"], time.time()-minutes*60, keys, limit)

    @app.get("/api/printers/{did}/aggregate")
    async def aggregate(did: str, request: Request, metric: str = Query(min_length=1, max_length=96),
                        minutes: int = Query(60, ge=1, le=10080), bucket_seconds: int = Query(60, ge=60, le=86400)):
        m, d = device(request, did)
        return await asyncio.to_thread(m.store.aggregate, did, d["source"], metric,
                                       time.time()-minutes*60, bucket_seconds)

    @app.get("/api/printers/{did}/export")
    async def export(did: str, request: Request, format: Literal["csv", "json"] = "csv",
                     minutes: int = Query(60, ge=1, le=10080)):
        rows = await history(did, request, minutes, "", 20000)
        headers = {"Content-Disposition": f'attachment; filename="printpulse-{did}.{format}"',
                   "X-PrintPulse-Limit": "20000"}
        if format == "json":
            return JSONResponse(rows, headers=headers)
        out = io.StringIO(newline="")
        writer = csv.writer(out)
        fields = ("device", "source", "ts", "metric", "value", "unit", "quality", "report_id")
        writer.writerow(fields)
        for row in rows:
            # Keep untrusted text literal when opened in a spreadsheet.
            vals = [row[k] for k in fields]
            writer.writerow(["'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                             else v for v in vals])
        return Response(out.getvalue(), media_type="text/csv", headers=headers)

    @app.websocket("/ws/{did}")
    async def updates(ws: WebSocket, did: str):
        m = ws.app.state.monitor
        if did not in m.devices:
            await ws.close(code=1008)
            return
        await ws.accept()
        previous = None
        token = ws.cookies.get(identity.COOKIE)
        next_check = 0
        try:
            while True:
                if time.monotonic() >= next_check:
                    if not await asyncio.to_thread(identity.signed_in,home,token):
                        await ws.close(code=1008)
                        return
                    next_check=time.monotonic()+5
                current = m.versions.get(did, 0)
                if current != previous:
                    await ws.send_json({"revision": current})
                    previous = current
                try:
                    # Clients never submit commands through this socket.
                    await asyncio.wait_for(ws.receive_text(), timeout=1)
                except TimeoutError:
                    pass
        except (WebSocketDisconnect, RuntimeError, OSError):
            pass

    @app.get("/api/android/download")
    def android_download():
        from fastapi.responses import FileResponse
        apk=Path(__file__).resolve().parents[1]/"downloads"/("PrintPulse-Android.apk" if relay.hosted() else "PrintPulse.apk")
        if not apk.is_file() and not mobile_host:
            apk=apk.with_name("PrintPulse-Android.apk")
        if not apk.is_file():
            raise HTTPException(404,"Build the Android app for this workspace first.")
        return FileResponse(apk, filename="PrintPulse.apk",media_type="application/vnd.android.package-archive")

    ui = Path(frontend or os.environ.get("PRINTPULSE_FRONTEND") or home / "frontend" / "out")
    if (ui / "index.html").is_file():
        app.mount("/", StaticFiles(directory=ui, html=True), name="dashboard")
    return app
