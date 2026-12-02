"""Private, file-backed model collections shared by the workspace owner's devices."""

import asyncio
import hashlib
import io
import json
import os
import secrets
import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from PIL import Image

from . import measurements, mesh_preview, slicing

MIB = 1024 * 1024
RESERVE = 192 * MIB
SCHEMA = """
CREATE TABLE IF NOT EXISTS models(
 id TEXT PRIMARY KEY, collection TEXT NOT NULL, title TEXT NOT NULL,
 cover TEXT, cover_kind TEXT NOT NULL DEFAULT 'Part preview',
 UNIQUE(collection, title));
CREATE TABLE IF NOT EXISTS assets(
 id TEXT PRIMARY KEY, model TEXT REFERENCES models(id), collection TEXT NOT NULL,
 name TEXT NOT NULL, folder TEXT NOT NULL DEFAULT '', path TEXT NOT NULL UNIQUE,
 size INTEGER NOT NULL, digest TEXT NOT NULL, preview TEXT, dimensions TEXT, facets INTEGER,
 UNIQUE(model, digest, name));
CREATE INDEX IF NOT EXISTS model_assets ON assets(model);
"""


def location(home):
    return Path(os.environ.get("PRINTPULSE_LIBRARY_DIR") or home / "library").resolve()


@contextmanager
def catalog(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(root / "catalog.sqlite3", timeout=15)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='assets'").fetchone():
            db.executescript(SCHEMA)
        with db:
            yield db
    finally:
        db.close()


def stored(root, relative):
    if not relative:
        raise HTTPException(404, "Image unavailable.")
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "Library file unavailable.")
    return path


def model(db, mid):
    row = db.execute("SELECT * FROM models WHERE id=?", (mid,)).fetchone()
    if not row:
        raise HTTPException(404, "Unknown library model.")
    return row


def asset(db, key):
    row = db.execute("SELECT * FROM assets WHERE id=?", (key,)).fetchone()
    if not row:
        raise HTTPException(404, "Unknown library file.")
    return row


def public_file(row):
    return dict(
        id=row["id"],
        name=row["name"],
        folder=row["folder"],
        size=row["size"],
        part=bool(row["preview"]),
        facets=row["facets"],
        dimensions=json.loads(row["dimensions"]) if row["dimensions"] else None,
    )


def label(value):
    value = value.strip()
    if (
        not value
        or len(value) > 100
        or not value.isprintable()
        or any(c in value for c in "/\\")
    ):
        raise HTTPException(422, "Use a short name without slashes.")
    return value


def space(root, size):
    if shutil.disk_usage(root).free < RESERVE + size:
        raise HTTPException(409, "Please free library storage before adding this file.")


def add_part(root, raw, filename, collection, title, mid):
    name = label(filename)
    if not name.lower().endswith(".stl"):
        raise HTTPException(422, "Choose an STL file.")
    if not mid:
        collection, title = label(collection), label(title)
    try:
        image, dimensions, facets = mesh_preview.preview(raw)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(422, str(exc)) from None
    digest = hashlib.sha256(raw).hexdigest()
    key = secrets.token_hex(16)
    dest = root / "additions" / key
    try:
        with catalog(root) as db:
            db.execute("BEGIN IMMEDIATE")
            if mid:
                collection = model(db, mid)["collection"]
            else:
                mid = secrets.token_hex(16)
                db.execute(
                    "INSERT OR IGNORE INTO models(id,collection,title) VALUES(?,?,?)",
                    (mid, collection, title),
                )
                mid = db.execute(
                    "SELECT id FROM models WHERE collection=? AND title=?",
                    (collection, title),
                ).fetchone()[0]
            existing = db.execute(
                "SELECT id FROM assets WHERE model=? AND name=? AND digest=?",
                (mid, name, digest),
            ).fetchone()
            if existing:
                return {"model": mid, "id": existing[0]}
            space(root, len(raw) + len(image))
            dest.mkdir(mode=0o700, parents=True)
            (dest / "part.stl").write_bytes(raw)
            (dest / "preview.webp").write_bytes(image)
            prefix = dest.relative_to(root).as_posix() + "/"
            db.execute(
                "INSERT INTO assets VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    mid,
                    collection,
                    name,
                    "",
                    prefix + "part.stl",
                    len(raw),
                    digest,
                    prefix + "preview.webp",
                    json.dumps(dimensions),
                    facets,
                ),
            )
            db.execute(
                "UPDATE models SET cover=? WHERE id=? AND cover IS NULL",
                (prefix + "preview.webp", mid),
            )
    except Exception:
        for file in (dest / "part.stl", dest / "preview.webp"):
            file.unlink(missing_ok=True)
        if dest.is_dir():
            dest.rmdir()
        raise
    return {"model": mid, "id": key}


def routes(home):
    router = APIRouter(prefix="/api/library")
    root = location(home)
    rendering = asyncio.Semaphore(1)

    @router.get("")
    def overview():
        with catalog(root) as db:
            models = [
                dict(r)
                for r in db.execute("""SELECT m.id,m.title,m.collection,m.cover_kind,
                    count(a.preview) parts,count(a.id) files FROM models m LEFT JOIN assets a ON a.model=m.id
                    GROUP BY m.id ORDER BY m.collection COLLATE NOCASE,m.title COLLATE NOCASE""")
            ]
            n, size = db.execute(
                "SELECT count(*),coalesce(sum(size),0) FROM assets"
            ).fetchone()
        return dict(
            models=models, files=n, bytes=size, free=shutil.disk_usage(root).free
        )

    @router.get("/models/{mid}")
    def detail(mid: str):
        with catalog(root) as db:
            row = model(db, mid)
            files = [
                public_file(r)
                for r in db.execute(
                    "SELECT * FROM assets WHERE model=? ORDER BY name COLLATE NOCASE,folder",
                    (mid,),
                )
            ]
            shared = [
                public_file(r)
                for r in db.execute(
                    "SELECT * FROM assets WHERE model IS NULL AND collection=? ORDER BY name",
                    (row["collection"],),
                )
            ]
            return dict(
                id=mid,
                title=row["title"],
                collection=row["collection"],
                cover_kind=row["cover_kind"],
                files=files,
                shared=shared,
            )

    @router.get("/models/{mid}/cover")
    def cover(mid: str):
        with catalog(root) as db:
            path = stored(root, model(db, mid)["cover"])
        return FileResponse(path, media_type="image/webp")

    @router.get("/files/{key}/preview")
    def part_preview(key: str):
        with catalog(root) as db:
            path = stored(root, asset(db, key)["preview"])
        return FileResponse(path, media_type="image/webp")

    @router.get("/files/{key}/download/{name}")
    def download(key: str, name: str):
        with catalog(root) as db:
            row = asset(db, key)
            if row["name"] != name:
                raise HTTPException(404, "Unknown library file.")
            path = stored(root, row["path"])
        return FileResponse(path, filename=name, media_type="application/octet-stream")

    @router.put("/parts")
    async def upload(
        request: Request,
        name: str = Query(max_length=100),
        collection: str = Query("", max_length=100),
        title: str = Query("", max_length=100),
        mid: str | None = Query(None, max_length=64),
    ):
        async with rendering:
            raw = await measurements.body(request, slicing.MAX_MODEL)
            return await asyncio.to_thread(
                add_part, root, raw, name, collection, title, mid
            )

    @router.put("/models/{mid}/cover")
    async def photo(mid: str, request: Request):
        with catalog(root) as db:
            model(db, mid)
        raw = await measurements.body(request, 8 * MIB)
        jpeg = await asyncio.to_thread(measurements.jpeg, raw, 1200)

        def replace():
            out = io.BytesIO()
            with Image.open(io.BytesIO(jpeg)) as im:
                im.save(out, "WEBP", quality=88)
            data = out.getvalue()
            folder = root / "photos"
            folder.mkdir(exist_ok=True, mode=0o700)
            dest = folder / (mid + "-" + secrets.token_hex(8) + ".webp")
            try:
                with catalog(root) as db:
                    db.execute("BEGIN IMMEDIATE")
                    old = model(db, mid)["cover"]
                    space(root, len(data))
                    dest.write_bytes(data)
                    db.execute(
                        "UPDATE models SET cover=?,cover_kind='Finished print photo' WHERE id=?",
                        (dest.relative_to(root).as_posix(), mid),
                    )
            except Exception:
                dest.unlink(missing_ok=True)
                raise
            if old and old.startswith("photos/"):
                (root / old).unlink(missing_ok=True)

        await asyncio.to_thread(replace)
        return {"ok": True}

    @router.post("/files/{key}/prepare/{did}")
    def prepare(key: str, did: str):
        with catalog(root) as db:
            row = asset(db, key)
            if not row["preview"] or row["size"] > slicing.MAX_MODEL:
                raise HTTPException(422, "Choose a supported STL part.")
            path = stored(root, row["path"])
        import re

        safe = re.sub(r"[^a-zA-Z0-9 ()_.-]", "_", Path(row["name"]).stem)[:65]
        return slicing.submit_model(
            home, did, "Part " + safe + ".stl", path.read_bytes()
        )

    return router
