import asyncio
import contextlib
import subprocess
import time

from .adapters import ConnectionIssue, Demonstration, StockLAN, probe
from .normalize import normalise
from .network import poll_network


class Monitor:
    def __init__(self, store):
        self.store = store
        self.devices = {}
        self.tasks = {}
        self.states = {}
        self.versions = {}
        self.lock = asyncio.Lock()
        self.adapters = {"anycubic-lan": StockLAN(), "demo": Demonstration()}

    def public(self, d):
        return {k: d[k] for k in ("id", "host", "name", "source", "poll", "retention", "lan_ready")} | {
            "connection": self.states.get(d["id"], "connecting")}

    async def set_state(self, did, state):
        if self.states.get(did) != state:
            await asyncio.to_thread(self.store.log, did, "connection", state)
            self.states[did] = state
            self.versions[did] = self.versions.get(did, 0) + 1

    async def start(self):
        for device in self.store.devices():
            await self.watch(device)

    async def stop(self):
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)

    async def watch(self, device):
        did = device["id"]
        if self.devices.get(did) == device and did in self.tasks and not self.tasks[did].done():
            return
        if did in self.tasks:
            self.tasks[did].cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.tasks[did]
        self.devices[did] = device
        if device["source"] == "anycubic-lan" and not device["lan_ready"]:
            if device["lan_requested"]:
                self.states[did] = "Waiting for printer discovery"
                self.tasks[did] = asyncio.create_task(self.await_lan(device))
                return
            self.tasks.pop(did, None)
            self.states[did] = "Waiting for LAN mode"
            self.versions[did] = self.versions.get(did, 0) + 1
            return
        self.states[did] = "connecting"
        self.tasks[did] = asyncio.create_task(self.run_device(device))

    async def await_lan(self, device):
        did = device["id"]
        while True:
            try:
                info = await probe(device["host"])
            except ConnectionIssue:
                await self.set_state(did, "Waiting for printer discovery · retries every 30 s")
            else:
                if info.identity != device["identity"]:
                    await self.set_state(did, "A different printer answered at the registered address")
                elif info.mode != "lan":
                    await self.set_state(did, "Waiting for the printer to advertise LAN mode")
                else:
                    async with self.lock:
                        connected = await asyncio.to_thread(self.store.register, info.identity, device["name"],
                            device["source"], device["host"], device["poll"], device["retention"], True)
                        self.devices[did] = connected
                    await self.set_state(did, "Connecting to the printer report channel")
                    await self.run_device(connected)
                    return
            await asyncio.sleep(30)

    async def run_device(self, device):
        async with asyncio.TaskGroup() as group:
            group.create_task(self.collect(device))
            if device["source"] != "demo" and device["identity"].startswith("mac-"):
                group.create_task(self.network(device))

    async def network(self, device):
        did = device["id"]
        while True:
            try:
                batch = await poll_network(device)
            except (OSError, TimeoutError, subprocess.TimeoutExpired):
                batch = None
            if batch:
                await asyncio.to_thread(self.store.append, did, batch, time.time(), "windows-icmp")
                self.versions[did] = self.versions.get(did, 0) + 1
            await asyncio.sleep(max(15, device["poll"]))

    async def collect(self, device):
        did = device["id"]
        retry, next_prune = 2, 0
        while True:
            try:
                if time.time() >= next_prune:
                    await asyncio.to_thread(self.store.prune, did, device["retention"])
                    next_prune = time.time() + 3600
                async with contextlib.aclosing(self.adapters[device["source"]].packets(device)) as packets:
                    async for packet in packets:
                        now = time.time()
                        batch = normalise(packet)
                        if batch is None:
                            continue
                        await asyncio.to_thread(self.store.append, did, batch, now)
                        await self.set_state(did, "receiving")
                        self.versions[did] = self.versions.get(did, 0) + 1
                        retry = 2
                        if now >= next_prune:
                            await asyncio.to_thread(self.store.prune, did, device["retention"])
                            next_prune = now + 3600
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                message = str(exc) if isinstance(exc, ConnectionIssue) else "Connection or collection unavailable"
                await self.set_state(did, message)
            await asyncio.sleep(retry)
            retry = min(60, retry * 2)
