"""On-demand, identity-pinned media operations for the stock Kobra S1."""
import asyncio
import json
import time
import uuid
from urllib.parse import urlsplit

import aiohttp
from anycubic_lan.client import command_topic

from .adapters import ConnectionIssue, identify, stock_session


def endpoint(device, url, camera):
    parts = urlsplit(url or "")
    port, path = (18088, "/flv") if camera else (18910, "/gcode_upload")
    if (parts.scheme != "http" or parts.netloc != f"{device['host']}:{port}"
            or parts.path != path or parts.fragment or (not camera and not parts.query)):
        raise ConnectionIssue("The printer advertised an unsupported media endpoint.")
    return parts


async def discovery(device, session):
    info, doc = await identify(session, device["host"])
    if info.identity != device["identity"] or info.mode != "lan" or str(doc.get("modelId")) != "20025":
        raise ConnectionIssue("The registered Kobra S1 must be connected in LAN mode.")
    return doc


async def send_sliced(device, path, filename):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300, sock_connect=5), trust_env=False) as session:
        doc = await asyncio.wait_for(discovery(device, session), 6)
        dest = endpoint(device, doc.get("fileUploadurl"), False)
        with path.open("rb") as file:
            form = aiohttp.FormData(quote_fields=False)
            form.add_field("filename", filename)
            form.add_field("gcode", file, filename=filename, content_type="application/octet-stream")
            async with session.post(dest.geturl(), data=form, allow_redirects=False) as response:
                if response.status != 200:
                    raise ConnectionIssue("Printer refused the file.")
                payload = bytearray()
                async for block in response.content.iter_chunked(4096):
                    payload.extend(block)
                    if len(payload) > 16384:
                        raise ConnectionIssue("Unexpected printer receipt.")
                receipt = json.loads(payload)
                if not isinstance(receipt, dict) or receipt.get("code") not in (0, 200, "0", "200"):
                    raise ConnectionIssue("Printer did not confirm file delivery.")
                saved = receipt.get("data")
                if isinstance(saved, dict) and saved.get("gcode") and saved["gcode"] != filename:
                    raise ConnectionIssue("Printer reported a different stored filename.")


async def view_camera(device, consume):
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=12)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
        doc = await asyncio.wait_for(discovery(device, session), 6)
        address = endpoint(device, doc.get("rtspUrl"), True)
        async with stock_session(device) as (client, info, credentials):
            topic = command_topic(info.model_id, credentials.device_id, "video")
            await client.publish(topic, json.dumps({"type":"video", "action":"startCapture", "data":{},
                "timestamp":int(time.time()*1000), "msgid":str(uuid.uuid4())}), qos=0)
            await asyncio.sleep(.6)
            async with session.get(address.geturl(), allow_redirects=False) as stream:
                if stream.status != 200:
                    raise ConnectionIssue("Camera is unavailable.")
                header = await stream.content.readexactly(13)
                if not header.startswith(b"FLV"):
                    raise ConnectionIssue("Camera did not supply video.")
                await consume(header)
                async for block in stream.content.iter_chunked(32768):
                    await consume(block)
