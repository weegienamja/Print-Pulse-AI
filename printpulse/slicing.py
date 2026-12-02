"""Slice STL geometry on the paired collector with operator-selected OrcaSlicer profiles."""

import asyncio
import json
import os
import secrets
import shutil
import struct
import tempfile
import time
from pathlib import Path

import aiohttp
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import child_process, measurements, transfers
from .identity import database

MAX_MODEL = 16 * 1024**2


def settings(home):
    file = home / "slicer.json"
    if not file.is_file():
        return None
    try:
        paths = json.loads(file.read_text(encoding="utf-8-sig"))
        keys = ("executable", "machine", "process", "filament")
        if not all(
            isinstance(paths.get(k), str)
            and Path(paths[k]).is_absolute()
            and Path(paths[k]).is_file()
            for k in keys
        ):
            return None
        return paths
    except (OSError, UnicodeError, ValueError, AttributeError):
        return None


def model_valid(raw):
    if (
        len(raw) >= 84
        and 0 < struct.unpack_from("<I", raw, 80)[0] <= 320000
        and len(raw) == 84 + 50 * struct.unpack_from("<I", raw, 80)[0]
    ):
        return True
    return (
        raw.lstrip().lower().startswith(b"solid")
        and b"facet normal" in raw
        and b"endsolid" in raw[-1024:]
        and b"\0" not in raw
    )


async def slice_plate(config, source, dest):
    args = [
        config["executable"],
        "--load-settings",
        config["machine"] + ";" + config["process"],
        "--load-filaments",
        config["filament"],
        "--arrange",
        "1",
        "--slice",
        "0",
        "--export-3mf",
        str(dest),
        str(source),
    ]
    await child_process.run(args, 240, cwd=source.parent)
    if not dest.is_file() or not 0 < dest.stat().st_size <= transfers.MAX_SIZE:
        raise ValueError("Slicer failed to produce a supported plate")
    await asyncio.to_thread(transfers.validate, dest, "slice.gcode.3mf")


def folder(home):
    root = home / "models"
    root.mkdir(mode=0o700, exist_ok=True)
    return root


def pending(home):
    with database(home) as db:
        db.execute(
            "UPDATE slice_jobs SET state='expired' WHERE state IN ('queued','slicing','returning') AND created<?",
            (time.time() - 900,),
        )
        for row in db.execute(
            "SELECT id FROM slice_jobs WHERE state IN ('staged','failed','expired')"
        ):
            (folder(home) / row[0]).unlink(missing_ok=True)
        db.execute(
            "DELETE FROM slice_jobs WHERE created<? AND state IN ('staged','failed','expired')",
            (time.time() - 7 * 86400,),
        )
        return [
            r[0]
            for r in db.execute(
                "SELECT id FROM slice_jobs WHERE state='queued' ORDER BY created LIMIT 1"
            )
        ]


class Size(BaseModel):
    size: int = Field(gt=0, le=transfers.MAX_SIZE)


def check_submission(home, did, name):
    from .specialist import capabilities

    if not capabilities(home, did)["slicer"]:
        raise HTTPException(409, "Configure the collector slicer first.")
    if not name.lower().endswith(".stl") or not transfers.safe_name(
        name[:-4] + ".gcode"
    ):
        raise HTTPException(422, "Choose an STL with a simple filename.")


def submit_model(home, did, name, raw):
    check_submission(home, did, name)
    if not model_valid(raw):
        raise HTTPException(422, "Choose a valid STL under 16 MiB.")
    key = secrets.token_hex(16)
    path = folder(home) / key
    try:
        with database(home) as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM devices WHERE id=? AND source='anycubic-lan' AND lan_ready=1",
                (did,),
            ).fetchone():
                raise HTTPException(404, "Unknown LAN printer.")
            if db.execute(
                "SELECT count(*) FROM slice_jobs WHERE state IN ('queued','returning','slicing')"
            ).fetchone()[0] >= 3 or shutil.disk_usage(home).free < 192 * 1024**2 + len(
                raw
            ):
                raise HTTPException(409, "Slicer queue is full.")
            path.write_bytes(raw)
            db.execute(
                "INSERT INTO slice_jobs VALUES(?,?,?,?,'queued',NULL)",
                (key, did, name, time.time()),
            )
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return {"id": key}


def mount(router, home, auth):
    from fastapi.responses import FileResponse

    @router.put("/api/shop/{did}/model")
    async def submit(did: str, request: Request, name: str):
        check_submission(home, did, name)
        raw = await measurements.body(request, MAX_MODEL)
        return await asyncio.to_thread(submit_model, home, did, name, raw)

    @router.post("/relay/media/slice/{key}/claim", dependencies=auth)
    def claim(key: str):
        with database(home) as db:
            if not db.execute(
                "UPDATE slice_jobs SET state='slicing' WHERE id=? AND state='queued'",
                (key,),
            ).rowcount:
                raise HTTPException(409, "Slice already claimed.")
        return {"ok": True}

    @router.get("/relay/media/slice/{key}", dependencies=auth)
    def get(key: str):
        with database(home) as db:
            if not db.execute(
                "SELECT 1 FROM slice_jobs WHERE id=? AND state='slicing'", (key,)
            ).fetchone():
                raise HTTPException(404, "Unknown model.")
        return FileResponse(folder(home) / key, media_type="application/octet-stream")

    @router.post("/relay/media/slice/{key}/result", dependencies=auth)
    def output(key: str, size: Size):
        with database(home) as db:
            r = db.execute(
                "SELECT * FROM slice_jobs WHERE id=? AND state='slicing'", (key,)
            ).fetchone()
            if not r:
                raise HTTPException(409, "No active slice.")
        dest = transfers.new(
            home, r["device"], r["name"][:-4][:65] + ".gcode.3mf", size.size, True
        )
        with database(home) as db:
            if not db.execute(
                "UPDATE slice_jobs SET state='returning',plate=? WHERE id=? AND state='slicing'",
                (dest["id"], key),
            ).rowcount:
                raise HTTPException(409, "Result already received.")
        return {"ok": True}

    @router.put("/relay/media/slice/{key}/result", dependencies=auth)
    async def part(key: str, offset: int, request: Request):
        with database(home) as db:
            r = db.execute(
                "SELECT plate FROM slice_jobs WHERE id=? AND state='returning'", (key,)
            ).fetchone()
        if not r:
            raise HTTPException(409, "No active result.")
        outcome = await asyncio.to_thread(
            transfers.append,
            home,
            r[0],
            offset,
            await measurements.body(request, transfers.CHUNK),
        )
        if outcome["state"] in ("rejected", "staged"):
            with database(home) as db:
                db.execute(
                    "UPDATE slice_jobs SET state=? WHERE id=?",
                    ("staged" if outcome["state"] == "staged" else "failed", key),
                )
        return outcome

    @router.post("/relay/media/slice/{key}/failed", dependencies=auth)
    def failed(key: str):
        with database(home) as db:
            db.execute(
                "UPDATE slice_jobs SET state='failed' WHERE id=? AND state IN ('slicing','returning')",
                (key,),
            )
        return {"ok": True}


async def work(client, base, home, key):
    config = settings(home)
    if not config:
        return
    url = base + "/relay/media/slice/" + key
    async with client.post(url + "/claim", allow_redirects=False) as r:
        r.raise_for_status()
    try:
        with tempfile.TemporaryDirectory(prefix="printpulse-orca-") as tmp:
            src = Path(tmp) / "model.stl"
            dest = Path(tmp) / "plate.gcode.3mf"
            async with client.get(
                url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=120)
            ) as r:
                r.raise_for_status()
                with src.open("wb") as f:
                    async for block in r.content.iter_chunked(65536):
                        if f.tell() + len(block) > MAX_MODEL:
                            raise ValueError("Oversize model")
                        f.write(block)
            if not model_valid(src.read_bytes()):
                raise ValueError("Invalid STL")
            await slice_plate(config, src, dest)
            async with client.post(
                url + "/result",
                json={"size": dest.stat().st_size},
                allow_redirects=False,
            ) as r:
                r.raise_for_status()
            with dest.open("rb") as f:
                while data := f.read(transfers.CHUNK):
                    async with client.put(
                        url + "/result",
                        params={"offset": f.tell() - len(data)},
                        data=data,
                        allow_redirects=False,
                    ) as r:
                        r.raise_for_status()
    except (ValueError, OSError, TimeoutError, aiohttp.ClientError):
        async with client.post(url + "/failed", allow_redirects=False) as r:
            r.raise_for_status()
