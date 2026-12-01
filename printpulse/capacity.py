"""Measure the local filesystem and poll a read-only Hetzner capacity credential."""
import asyncio
import ipaddress
import json
import math
import os
from .relay import hosted
import shutil
import subprocess
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from .identity import database

INTERVAL = 600
GIB = 1024**3


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    warn_percent: int = Field(ge=1, le=99)
    min_gib: float = Field(ge=0, le=10000, allow_inf_nan=False)


def paired(home):
    if hosted():
        return True
    directory = home / "capacity-ssh"
    return (directory / "host").is_file() and (directory / "reader").is_file()


def read_meter(home):
    if hosted():
        fs = os.statvfs(home)
        try:
            held = (home.parent/"incoming"/".migration-reserve").stat().st_blocks * 512
        except OSError:
            held = 0
        return (int(time.time()), fs.f_blocks*fs.f_frsize, (fs.f_blocks-fs.f_bfree)*fs.f_frsize, fs.f_bavail*fs.f_frsize, held)
    directory = home / "capacity-ssh"
    host = str(ipaddress.IPv4Address((directory / "host").read_text().strip()))
    run = subprocess.run(
        ["ssh", "-T", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes",
         "-o", "ConnectTimeout=5", "-o", "ClearAllForwardings=yes", "-i", str(directory / "reader"),
         "printpulse-meter@" + host, "capacity"],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    sample = json.loads(run.stdout)
    keys = ("checked", "total", "used", "available", "reserve")
    if not isinstance(sample, dict) or any(type(sample.get(k)) is not int or sample[k] < 0 for k in keys):
        raise ValueError("Invalid storage measurement")
    if (not sample["total"] or sample["used"] + sample["available"] > sample["total"]
            or sample["reserve"] > sample["used"] or abs(time.time() - sample["checked"]) > 120):
        raise ValueError("Storage measurement out of range")
    return tuple(sample[k] for k in keys)


def preferences(home):
    with database(home) as db:
        row = db.execute("SELECT enabled,warn_percent,min_gib FROM capacity_preferences WHERE id=1").fetchone()
        return dict(enabled=bool(row["enabled"]), warn_percent=row["warn_percent"], min_gib=row["min_gib"])


def summary(home):
    pref = preferences(home)
    with database(home) as db:
        row = db.execute("SELECT * FROM capacity_history ORDER BY checked DESC LIMIT 1").fetchone()
    if not row:
        return None
    result = dict(row)
    usable = row["used"] + row["available"]
    percent = math.ceil(row["used"] * 100 / usable) if usable else 100
    result.update(percent=percent, stale=time.time() - row["checked"] > INTERVAL * 2,
                  low=percent >= pref["warn_percent"] or row["available"] < pref["min_gib"] * GIB)
    return result


def local_usage(home):
    disk = shutil.disk_usage(home)
    size = 0
    for name in ("telemetry.sqlite3", "telemetry.sqlite3-wal"):
        try:
            size += (home / name).stat().st_size
        except FileNotFoundError:
            continue
    return dict(total=disk.total, available=disk.free, database=size)


class CapacityMonitor:
    def __init__(self, home):
        self.home = home
        self.lock = asyncio.Lock()
        self.attempted = None
        self.failed = False

    async def refresh(self, manual=False):
        async with self.lock:
            if not paired(self.home) or not preferences(self.home)["enabled"]:
                return
            if self.attempted is not None and time.monotonic() - self.attempted < (20 if manual else INTERVAL):
                return
            self.attempted = time.monotonic()
            try:
                row = await asyncio.to_thread(read_meter, self.home)
                with database(self.home) as db:
                    db.execute("INSERT OR REPLACE INTO capacity_history VALUES(?,?,?,?,?)", row)
                    db.execute("DELETE FROM capacity_history WHERE checked<?", (time.time() - 31*86400,))
                self.failed = False
            except (OSError, subprocess.SubprocessError, ValueError, TypeError):
                self.failed = True

    async def poll(self):
        while True:
            await self.refresh()
            await asyncio.sleep(INTERVAL)

    def status(self):
        return dict(hosted=hosted(), paired=paired(self.home), preferences=preferences(self.home), server=summary(self.home),
                    failed=self.failed, interval_minutes=INTERVAL//60, local=local_usage(self.home))


def routes(meter):
    router = APIRouter()

    @router.get("/api/storage")
    def status():
        return meter.status()

    @router.post("/api/storage/refresh")
    async def refresh():
        await meter.refresh(manual=True)
        return meter.status()

    @router.post("/api/storage/preferences")
    async def save(body: Preferences):
        async with meter.lock:
            if body.enabled and not paired(meter.home):
                raise HTTPException(409, "Pair the server capacity reader on the Windows hub first.")
            with database(meter.home) as db:
                db.execute("UPDATE capacity_preferences SET enabled=?,warn_percent=?,min_gib=? WHERE id=1",
                           (int(body.enabled), body.warn_percent, body.min_gib))
        if body.enabled:
            await meter.refresh(manual=True)
        return meter.status()

    return router
