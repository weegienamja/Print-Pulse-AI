"""Pull hosted work through the collector's existing outbound connection."""
import asyncio
import contextlib
import tempfile
import os
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp

from . import transfers, actions, specialist, slicing
from .adapters import ConnectionIssue
from .printer_media import send_sliced, view_camera


async def deliver(client, base, monitor, key):
    target = base+"/relay/media/files/"+key
    async with client.post(target+"/claim",allow_redirects=False) as res:
        res.raise_for_status()
        item = await res.json()
    status = "rejected"
    try:
        device = monitor.devices[item["device"]]
        if device["source"] != "anycubic-lan" or not transfers.safe_name(item["name"]) or not 0<item["size"]<=transfers.MAX_SIZE:
            raise ValueError("Invalid transfer")
        with tempfile.TemporaryDirectory(prefix="printpulse-sliced-") as temp:
            path = Path(temp)/"plate"
            async with client.get(target,allow_redirects=False,timeout=aiohttp.ClientTimeout(total=300)) as res:
                res.raise_for_status()
                size = 0
                with path.open("wb") as out:
                    async for block in res.content.iter_chunked(65536):
                        size += len(block)
                        if size > item["size"]:
                            raise ValueError("Invalid file size")
                        out.write(block)
                if size!=item["size"]:
                    raise ValueError("Incomplete transfer")
            await asyncio.to_thread(transfers.validate,path,item["name"])
            status = "unconfirmed"
            await send_sliced(device,path,item["name"])
            status = "delivered"
    except (ConnectionIssue, ValueError, KeyError, OSError, aiohttp.ClientError, TimeoutError):
        pass
    for delay in (0,2,6,12):
        await asyncio.sleep(delay)
        try:
            async with client.post(target+"/finish",json={"state":status},allow_redirects=False) as res:
                res.raise_for_status()
            return
        except (aiohttp.ClientError,TimeoutError):
            continue


async def camera(client, base, monitor, item):
    device = monitor.devices[item["device"]]
    if device["source"]!="anycubic-lan" or not device["lan_ready"]:
        return
    host = urlsplit(base).netloc
    async with client.ws_connect("wss://"+host+"/relay/media/camera/"+item["id"],
                                 heartbeat=15,compress=0) as sock:
        sender = asyncio.create_task(view_camera(device,sock.send_bytes))
        closed = asyncio.create_task(sock.receive())
        try:
            done,_ = await asyncio.wait((sender,closed),return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in (sender,closed):
                task.cancel()
            await asyncio.gather(sender,closed,return_exceptions=True)


async def run(config, monitor):
    from . import local_detector
    running = {}
    headers = {"Authorization":"Bearer "+config["token"]}
    base = config["url"]
    async with aiohttp.ClientSession(headers=headers,timeout=aiohttp.ClientTimeout(total=15),trust_env=False) as client:
        try:
            while True:
                for key, task in tuple(running.items()):
                    if task.done():
                        with contextlib.suppress(Exception):
                            task.result()
                        del running[key]
                try:
                    headers={"X-PrintPulse-Workshop":"1","X-PrintPulse-Slicer":"1" if slicing.settings(monitor.home) else "0"}
                    if local_detector.model_file(monitor.home).is_file():
                        headers["X-PrintPulse-Detector"]="1"
                    if os.getenv("PRINTPULSE_NOZZLE_CAMERA"):
                        headers["X-PrintPulse-Nozzle"]=os.getenv("PRINTPULSE_NOZZLE_DEVICE","")
                    async with client.get(base+"/relay/media/work",headers=headers,allow_redirects=False) as res:
                        res.raise_for_status()
                        work = await res.json()
                    for item in work["cameras"][:3]:
                        k = item["id"]
                        if k not in running:
                            running[k] = asyncio.create_task(camera(client,base,monitor,item))
                    for item in work.get("nozzle",[])[:1]:
                        key="nozzle-"+item["id"]
                        if key not in running:
                            running[key]=asyncio.create_task(specialist.grab_nozzle(client,base,item))
                    if "detection" not in running and work.get("detections"):
                        running["detection"]=asyncio.create_task(local_detector.inspect(client,base,monitor.home,work["detections"][0]))
                    if "slicing" not in running and work.get("slices"):
                        running["slicing"]=asyncio.create_task(slicing.work(client,base,monitor.home,work["slices"][0]))
                    if "control" not in running and work.get("actions"):
                        running["control"] = asyncio.create_task(actions.deliver(client,base,monitor,work["actions"][0]))
                    if "file" not in running and work["files"]:
                        running["file"] = asyncio.create_task(deliver(client,base,monitor,work["files"][0]))
                except (ValueError,KeyError,TypeError,aiohttp.ClientError,TimeoutError):
                    await asyncio.sleep(4)
                await asyncio.sleep(2)
        finally:
            for task in running.values():
                task.cancel()
            await asyncio.gather(*running.values(),return_exceptions=True)
