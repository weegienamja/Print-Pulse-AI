"""Bounded, restart-safe spool for a single-owner workspace."""
import re
import secrets
import shutil
import stat
import time
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
from .identity import database

CHUNK = 512 * 1024
MAX_SIZE = 128 * 1024**2
MAX_TOTAL = 256 * 1024**2
FINAL = ("delivered", "rejected", "unconfirmed", "expired")


def safe_name(name):
    return bool(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ()_.-]{0,90}\.(?:gcode|3mf)", name, re.I))


def validate(path, name):
    if not safe_name(name):
        raise ValueError("Choose a .gcode or sliced .3mf with a simple filename.")
    if name.lower().endswith(".3mf"):
        try:
            with ZipFile(path) as bundle:
                members = bundle.infolist()
                if (len(members) > 4000 or sum(m.file_size for m in members) > 512 * 1024**2
                    or any(m.flag_bits & 1 or "\\" in m.filename or ":" in m.filename or
                           PurePosixPath(m.filename).is_absolute() or ".." in PurePosixPath(m.filename).parts
                           or stat.S_ISLNK(m.external_attr >> 16) for m in members)):
                    raise ValueError("Unsupported sliced archive.")
                gcode = next((m for m in members if re.fullmatch(r"Metadata/plate_\d+\.gcode", m.filename, re.I)), None)
                if not gcode:
                    raise ValueError("Export a sliced plate from your slicer first.")
                with bundle.open(gcode) as part:
                    head = part.read(65536)
        except (BadZipFile, NotImplementedError, RuntimeError, OSError):
            raise ValueError("The sliced archive could not be read.") from None
    else:
        with path.open("rb") as file:
            head = file.read(65536)
    if not head or b"\x00" in head or not re.search(rb"(?im)^\s*(?:;|[GMT]\d+\b)", head):
        raise ValueError("The file must contain sliced G-code.")


def folder(home):
    loc = home / "transfers"
    loc.mkdir(exist_ok=True, mode=0o700)
    return loc


def path_for(home, key):
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise HTTPException(404, "Unknown transfer.")
    return folder(home) / key


def new(home, device, name, size, review=False):
    if not safe_name(name) or not 0 < size <= MAX_SIZE:
        raise HTTPException(422, "Choose a sliced file up to 128 MiB with a simple filename.")
    key = secrets.token_hex(16)
    suffix = next(s for s in (".gcode.3mf",".3mf",".gcode") if name.lower().endswith(s))
    name = name[:-len(suffix)][:75] + "-" + key[:8] + suffix
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        reserved, count = db.execute("SELECT coalesce(sum(size),0),count(*) FROM transfers WHERE state IN ('uploading','queued','sending','staged')").fetchone()
        if count >= 8 or reserved + size > MAX_TOTAL or shutil.disk_usage(home).free < reserved + size + 192 * 1024**2:
            raise HTTPException(409, "The transfer queue is full.")
        db.execute("INSERT INTO transfers VALUES(?,?,?,?,0,'uploading',?)",(key,device,name,size,time.time()))
        if review:
            db.execute("INSERT INTO plates VALUES(?,?,?)",(key,device,""))
    return {"id":key,"name":name}


def record(db, key):
    row = db.execute("SELECT * FROM transfers WHERE id=?", (key,)).fetchone()
    if not row:
        raise HTTPException(404, "Unknown transfer.")
    return dict(row)


def append(home, key, offset, data):
    path = path_for(home, key)
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        item = record(db, key)
        if item["state"] != "uploading" or item["received"] != offset:
            raise HTTPException(409, "Upload position has changed.")
        end = offset + len(data)
        if not data or len(data) > CHUNK or end > item["size"]:
            raise HTTPException(413, "Invalid file chunk.")
        with path.open("r+b" if path.exists() else "wb") as f:
            f.seek(offset)
            f.write(data)
            f.truncate()
        state = "uploading"
        if end == item["size"]:
            try:
                validate(path, item["name"])
            except ValueError:
                state = "rejected"
            else:
                state = "staged" if db.execute("SELECT 1 FROM plates WHERE transfer=?",(key,)).fetchone() else "queued"
        db.execute("UPDATE transfers SET received=?,state=?,updated=? WHERE id=?", (end,state,time.time(),key))
    if state == "rejected":
        path.unlink(missing_ok=True)
    return {"received":end,"state":state}


def claim(home, key):
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("UPDATE transfers SET state='sending',updated=? WHERE id=? AND state='queued'",(time.time(),key)).rowcount != 1:
            raise HTTPException(409, "Transfer already claimed.")
        return record(db,key)


def finish(home, key, state):
    if state not in ("delivered","rejected","unconfirmed"):
        raise HTTPException(422, "Invalid transfer outcome.")
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        old = record(db,key)["state"]
        if old != state and old != "sending":
            raise HTTPException(409, "Transfer already closed.")
        db.execute("UPDATE transfers SET state=?,updated=? WHERE id=?", (state,time.time(),key))
    path_for(home,key).unlink(missing_ok=True)


def prune(home):
    now = time.time()
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE transfers SET state='expired',updated=? WHERE state IN ('uploading','queued','staged') AND updated<?",(now,now-86400))
        db.execute("UPDATE transfers SET state='unconfirmed',updated=? WHERE state='sending' AND updated<?",(now,now-1200))
        for row in db.execute("SELECT id FROM transfers WHERE state IN ('expired','unconfirmed','rejected','delivered')"):
            path_for(home,row[0]).unlink(missing_ok=True)
        db.execute("DELETE FROM transfers WHERE updated<? AND state IN ('expired','unconfirmed','rejected','delivered')",(now-7*86400,))


def listing(home, device):
    with database(home) as db:
        return [dict(r) for r in db.execute("SELECT * FROM transfers WHERE device=? ORDER BY updated DESC LIMIT 12",(device,))]


def pending(home):
    with database(home) as db:
        return [r[0] for r in db.execute("SELECT id FROM transfers WHERE state='queued' ORDER BY updated LIMIT 1")]
