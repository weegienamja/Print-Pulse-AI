"""Read-only, identity-checked Windows network measurements for one enrolled printer."""
import asyncio
import hashlib
import re
import subprocess
import sys

from .normalize import Batch

def mac_identity(mac):
    if not isinstance(mac, str):
        return None
    match = re.fullmatch(r"(?:uuid:fdm:)?([0-9a-f]{2}(?:[-:]?[0-9a-f]{2}){5})", mac.strip(), re.I)
    if not match:
        return None
    key = re.sub("[-:]", "", match.group(1)).lower()
    return "mac-" + hashlib.sha256(key.encode()).hexdigest()


def measure(host, identity, ping, arp):
    macs = re.findall(r"^\s*" + re.escape(host) + r"\s+([a-f0-9-]{17})\s+", arp, flags=re.I|re.M)
    if not macs or any(mac_identity(m) != identity for m in macs):
        return None
    # Windows may return process success for a router's unreachable reply. Require the target echo.
    echo = re.search(r"Reply from " + re.escape(host) + r":.*?time([=<])\s*(\d+)\s*ms.*?TTL=", ping, re.I)
    batch = Batch("network.echo", {"echo_reply": bool(echo)})
    batch.put("network.echo_reply", bool(echo), "boolean")
    if echo:
        bounded = echo.group(1) == "<"
        batch.put("network.rtt", int(echo.group(2)), "ms", "upper bound" if bounded else "observed")
        batch.raw["rtt_upper_bound"] = bounded
        batch.raw["rtt_ms"] = int(echo.group(2))
    else:
        batch.reset.add("network.rtt")
    return batch


async def poll_network(device):
    # asyncio subprocesses need the Proactor on Windows, while Paho requires Selector.
    # Run the bounded OS calls on a worker without changing the MQTT event loop.
    def collect():
        opts = dict(capture_output=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW)
        host = device["host"]
        out = subprocess.run(["ping.exe", "-4", "-n", "1", "-w", "1200", host], **opts).stdout
        arp = subprocess.run(["arp.exe", "-a", host], **opts).stdout
        return measure(host, device["identity"], out.decode("ascii","replace"), arp.decode("ascii","replace"))
    if sys.platform == "win32":
        return await asyncio.to_thread(collect)
    return None
