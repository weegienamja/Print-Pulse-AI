import asyncio
import sys
import contextlib
import socket

import uvicorn
from .web import make_app
from .storage import data_root
from .mobile_tls import configured_host, credentials


async def serve(server, mobile_host=None):
    stop_request = data_root() / "stop.request"
    stop_request.unlink(missing_ok=True)
    async def watch_stop():
        while not stop_request.exists():
            await asyncio.sleep(.5)
        server.should_exit = True
        stop_request.unlink(missing_ok=True)
    watcher = asyncio.create_task(watch_stop())
    mobile = None
    async def mobile_listener():
        nonlocal mobile
        while not server.started:
            await asyncio.sleep(.1)
        class Companion(uvicorn.Server):
            def capture_signals(self):
                return contextlib.nullcontext()
        # Bind explicitly to the selected private interface. One app lifespan owns all collectors.
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
            try:
                sock.bind((mobile_host,8787))
                tls=credentials(data_root(),mobile_host)
            except (OSError,ValueError) as exc:
                print("Phone listener unavailable. Check the configured PC address.", file=sys.stderr)
                return
            mobile=Companion(uvicorn.Config(server.config.app,host=mobile_host,port=8787,
                  lifespan="off",access_log=False,proxy_headers=False,**tls))
            await mobile.serve(sockets=[sock])
    companion=asyncio.create_task(mobile_listener()) if mobile_host else None
    try:
        await server.serve()
    finally:
        if companion:
            if mobile:
                mobile.should_exit=True
            else:
                companion.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await companion
        watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watcher


def main():
    mobile_host=configured_host(data_root())
    server = uvicorn.Server(uvicorn.Config(make_app(mobile_host=mobile_host), host="127.0.0.1", port=8786,
                                           access_log=False, proxy_headers=False))
    if sys.platform == "win32":
        # Paho registers socket readers. The default Windows Proactor loop does not.
        def windows_loop():
            loop = asyncio.SelectorEventLoop()
            asyncio.set_event_loop(loop)
            return loop
        asyncio.run(serve(server,mobile_host), loop_factory=windows_loop)
    else:
        asyncio.run(serve(server,mobile_host))

if __name__ == "__main__":
    main()
