"""Owner-facing print history, comparison evidence, preparation and inventory."""

import hashlib
import io
import json
import shutil
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from PIL import Image
from pydantic import BaseModel, Field
import qrcode

from . import actions, check_history, measurements, plates, transfers
from .identity import database


class Spool(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    material: str = Field(min_length=1, max_length=40)
    colour: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    grams: float = Field(ge=0, le=25000, allow_inf_nan=False)
    price_kg: float = Field(ge=0, le=15000, allow_inf_nan=False)


class Slot(BaseModel):
    slot: str = Field(pattern=r"^(?:ace\.\d{1,3}\.slot\.\d{1,2}|external|unassigned)$")


class Usage(BaseModel):
    spool: int = Field(gt=0)
    grams: float = Field(gt=0, le=25000, allow_inf_nan=False)


class Note(BaseModel):
    text: str = Field(max_length=5000)


class Rules(BaseModel):
    events: bool
    autopause: bool
    detector: bool
    first_layer: bool
    timelapse: bool = False


class Command(BaseModel):
    action: Literal["pause", "resume", "stop", "start"]
    run: int | None = None
    plate: str | None = None
    filament: Literal["ace", "external"] | None = None


def run_record(db, did, rid):
    row = db.execute(
        "SELECT * FROM print_runs WHERE id=? AND device=?", (rid, did)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Unknown print run.")
    return row


def check_device(db, did):
    if not db.execute("SELECT 1 FROM devices WHERE id=?", (did,)).fetchone():
        raise HTTPException(404, "Unknown printer.")


def plate_record(home, did, key):
    with database(home) as db:
        r = db.execute(
            """SELECT p.preview,t.name,t.state FROM plates p JOIN transfers t ON t.id=p.transfer
                        WHERE p.transfer=? AND p.device=?""",
            (key, did),
        ).fetchone()
    if not r:
        raise HTTPException(404, "Unknown plate.")
    if r["preview"]:
        return json.loads(r["preview"])
    if r["state"] != "staged":
        raise HTTPException(409, "Finish staging the plate first.")
    try:
        path = transfers.path_for(home, key)
        data = plates.preview(path, r["name"])
        with path.open("rb") as f:
            data["md5"] = hashlib.file_digest(
                f, lambda: hashlib.md5(usedforsecurity=False)
            ).hexdigest()
        data["size"] = path.stat().st_size
    except (ValueError, OSError) as exc:
        raise HTTPException(
            422, "Cannot preview this plate. " + str(exc)[:120]
        ) from None
    with database(home) as db:
        db.execute(
            "UPDATE plates SET preview=? WHERE transfer=? AND device=?",
            (json.dumps(data, separators=(",", ":")), key, did),
        )
    return data


def rows(cur):
    return [dict(r) for r in cur]


def routes(home):
    router = APIRouter(prefix="/api/shop")

    @router.get("/{did}")
    def dashboard(did: str, before: int = Query(default=2**63 - 1, gt=0, le=2**63 - 1)):
        from . import specialist

        with database(home) as db:
            check_device(db, did)
            rules = db.execute(
                "SELECT * FROM workshop_rules WHERE device=?", (did,)
            ).fetchone()
            return dict(
                runs=rows(
                    db.execute(
                        """SELECT id,filename,started,ended,updated,state,progress FROM print_runs
                        WHERE device=? AND id<? ORDER BY id DESC LIMIT 31""",
                        (did, before),
                    )
                ),
                spools=rows(
                    db.execute("SELECT * FROM workshop_spools ORDER BY name,id")
                ),
                slots=[
                    r[0].rsplit(".", 1)[0]
                    for r in db.execute(
                        "SELECT metric FROM latest WHERE device=? AND metric LIKE 'ace.%.slot.%.material' ORDER BY metric",
                        (did,),
                    )
                ],
                queue=rows(
                    db.execute(
                        """SELECT t.id,t.name,t.state,t.updated FROM transfers t JOIN plates p ON p.transfer=t.id
                    WHERE t.device=? ORDER BY t.updated DESC LIMIT 24""",
                        (did,),
                    )
                ),
                slices=rows(
                    db.execute(
                        "SELECT id,name,state,created FROM slice_jobs WHERE device=? ORDER BY created DESC LIMIT 8",
                        (did,),
                    )
                ),
                commands=rows(
                    db.execute(
                        "SELECT id,action,state,created FROM printer_actions WHERE device=? ORDER BY id DESC LIMIT 6",
                        (did,),
                    )
                ),
                rules=dict(rules)
                if rules
                else dict(
                    events=0, autopause=0, detector=0, first_layer=0, timelapse=0
                ),
                capabilities=specialist.capabilities(home, did),
            )

    @router.post("/{did}/rules")
    def rules(did: str, settings: Rules):
        with database(home) as db:
            check_device(db, did)
            db.execute(
                """INSERT INTO workshop_rules(device,events,autopause,detector,first_layer,timelapse) VALUES(?,?,?,?,?,?)
                ON CONFLICT(device) DO UPDATE SET events=excluded.events,autopause=excluded.autopause,
                detector=excluded.detector,first_layer=excluded.first_layer,timelapse=excluded.timelapse""",
                (
                    did,
                    settings.events,
                    settings.autopause,
                    settings.detector,
                    settings.first_layer,
                    settings.timelapse,
                ),
            )
        return {"ok": True}

    @router.get("/{did}/runs/{rid}")
    def detail(did: str, rid: int):
        with database(home) as db:
            row = run_record(db, did, rid)
            end = row["ended"] or row["updated"] + 1
            args = (did, row["started"], end)
            checks = rows(
                db.execute(
                    """SELECT h.call_id AS id,h.captured,h.category,h.observation,
                EXISTS(SELECT 1 FROM camera_frames f WHERE f.call_id=h.call_id AND f.captured>?) AS image,
                CASE WHEN c.status='complete' THEN c.estimate*h.price_factor END AS cost
                FROM camera_checks h JOIN provider_calls c ON c.id=h.call_id
                WHERE h.device=? AND h.captured>=? AND h.captured<? ORDER BY h.captured""",
                    (time.time() - check_history.FRAME_LIFETIME, *args),
                )
            )
            cost_rows = db.execute(
                """SELECT c.estimate,c.status,p.ts FROM run_model_cost p JOIN provider_calls c ON c.id=p.call_id
                                    WHERE p.device=? AND p.ts>=? AND p.ts<?""",
                args,
            ).fetchall()
            cost = sum(c["cost"] or 0 for c in checks) + sum(
                c[0] * check_history.price_factor(c[2])
                for c in cost_rows
                if c[1] == "complete"
            )
            return dict(
                run={
                    k: row[k]
                    for k in (
                        "id",
                        "filename",
                        "started",
                        "ended",
                        "updated",
                        "state",
                        "notes",
                        "progress",
                    )
                },
                has_photo=bool(row["photo"]),
                resonance=json.loads(row["resonance"] or "null"),
                checks=checks,
                cost=cost,
                unknown_cost=sum(c["cost"] is None for c in checks)
                + sum(c[1] != "complete" for c in cost_rows),
                trace=rows(
                    db.execute(
                        "SELECT minute,nozzle,bed FROM run_trace WHERE run=? ORDER BY minute",
                        (rid,),
                    )
                ),
                events=rows(
                    db.execute(
                        "SELECT ts,detail FROM run_events WHERE run=? ORDER BY id",
                        (rid,),
                    )
                ),
                alerts=rows(
                    db.execute(
                        "SELECT id,observation,diagnosis FROM watch_alerts WHERE device=? AND created>=? AND created<? AND category!='printer_event'",
                        args,
                    )
                ),
                captures=rows(
                    db.execute(
                        "SELECT id,ts,source,result,score,jpeg IS NOT NULL AS image FROM visual_checks WHERE run=? ORDER BY id",
                        (rid,),
                    )
                ),
                usage=rows(
                    db.execute(
                        "SELECT s.name,u.grams,u.cost FROM spool_use u JOIN workshop_spools s ON s.id=u.spool WHERE run=?",
                        (rid,),
                    )
                ),
            )

    @router.post("/{did}/runs/{rid}/notes")
    def notes(did: str, rid: int, body: Note):
        with database(home) as db:
            run_record(db, did, rid)
            db.execute("UPDATE print_runs SET notes=? WHERE id=?", (body.text, rid))
        return {"ok": True}

    @router.put("/{did}/runs/{rid}/{kind}")
    async def attach(
        did: str, rid: int, kind: Literal["photo", "resonance"], request: Request
    ):
        import asyncio

        if shutil.disk_usage(home).free < 64 * 1024**2:
            raise HTTPException(507, "Workspace storage is low.")
        raw = await measurements.body(request, 8 * 1024**2)
        value = await asyncio.to_thread(
            measurements.jpeg if kind == "photo" else measurements.resonance, raw
        )
        with database(home) as db:
            run_record(db, did, rid)
            db.execute(
                f"UPDATE print_runs SET {kind}=? WHERE id=?",
                (value if kind == "photo" else json.dumps(value), rid),
            )
        return {"ok": True}

    @router.get("/{did}/runs/{rid}/photo")
    def photo(did: str, rid: int):
        with database(home) as db:
            image = run_record(db, did, rid)["photo"]
        if not image:
            raise HTTPException(404, "No close-up saved.")
        return Response(image, media_type="image/jpeg")

    @router.get("/{did}/runs/{rid}/frames/{frame}")
    def frame(did: str, rid: int, frame: int):
        with database(home) as db:
            run_record(db, did, rid)
            r = db.execute(
                "SELECT jpeg FROM visual_checks WHERE id=? AND run=?", (frame, rid)
            ).fetchone()
        if not r or not r[0]:
            raise HTTPException(404, "Frame unavailable.")
        return Response(r[0], media_type="image/jpeg")

    @router.get("/{did}/runs/{rid}/timelapse.webp")
    def replay(did: str, rid: int):
        with database(home) as db:
            run = run_record(db, did, rid)
            frames = db.execute(
                """SELECT ts,jpeg FROM (SELECT ts,jpeg FROM visual_checks WHERE run=? AND jpeg IS NOT NULL
            UNION ALL SELECT f.captured,f.jpeg FROM camera_frames f JOIN camera_checks h USING(call_id)
            WHERE h.device=? AND f.captured>=? AND f.captured<? AND f.captured>?) ORDER BY ts""",
                (
                    rid,
                    did,
                    run["started"],
                    run["ended"] or time.time(),
                    time.time() - check_history.FRAME_LIFETIME,
                ),
            )
            # Limit memory even for long prints; select evenly spaced frames by timestamp.
            chosen = []
            spacing = max(1, ((run["ended"] or run["updated"]) - run["started"]) / 90)
            for ts, data in frames:
                if len(chosen) < 90 and (not chosen or ts >= chosen[-1][0] + spacing):
                    with Image.open(io.BytesIO(data)) as im:
                        im.thumbnail((384, 216))
                        chosen.append((ts, im.convert("RGB")))
        if not chosen:
            raise HTTPException(404, "No retained frames for this print.")
        output = io.BytesIO()
        chosen[0][1].save(
            output,
            "WEBP",
            save_all=True,
            append_images=[im for _, im in chosen[1:]],
            duration=500,
            loop=0,
        )
        return Response(output.getvalue(), media_type="image/webp")

    @router.post("/{did}/spools")
    def new_spool(did: str, body: Spool):
        with database(home) as db:
            check_device(db, did)
            idx = db.execute(
                "INSERT INTO workshop_spools(name,material,colour,grams,price_kg) VALUES(?,?,?,?,?)",
                (body.name, body.material, body.colour, body.grams, body.price_kg),
            ).lastrowid
        return {"id": idx}

    @router.post("/{did}/spools/{sid}/slot")
    def move(did: str, sid: int, body: Slot):
        with database(home) as db:
            db.execute("BEGIN IMMEDIATE")
            check_device(db, did)
            if not db.execute(
                "SELECT 1 FROM workshop_spools WHERE id=?", (sid,)
            ).fetchone():
                raise HTTPException(404, "Unknown spool.")
            db.execute(
                "UPDATE workshop_spools SET device=NULL,slot=NULL WHERE device=? AND slot=?",
                (did, body.slot),
            )
            db.execute(
                "UPDATE workshop_spools SET device=?,slot=? WHERE id=?",
                (
                    None if body.slot == "unassigned" else did,
                    None if body.slot == "unassigned" else body.slot,
                    sid,
                ),
            )
        return {"ok": True}

    @router.get("/{did}/spools/{sid}/label.png")
    def label(did: str, sid: int, request: Request):
        with database(home) as db:
            check_device(db, did)
            if not db.execute(
                "SELECT 1 FROM workshop_spools WHERE id=?", (sid,)
            ).fetchone():
                raise HTTPException(404, "Unknown spool.")
        out = io.BytesIO()
        qrcode.make(str(request.base_url) + "#spool/" + did + "/" + str(sid)).save(
            out, format="PNG"
        )
        return Response(out.getvalue(), media_type="image/png")

    @router.post("/{did}/runs/{rid}/usage")
    def usage(did: str, rid: int, body: Usage):
        with database(home) as db:
            db.execute("BEGIN IMMEDIATE")
            run_record(db, did, rid)
            spool = db.execute(
                "SELECT * FROM workshop_spools WHERE id=?", (body.spool,)
            ).fetchone()
            if not spool:
                raise HTTPException(404, "Unknown spool.")
            old = db.execute(
                "SELECT grams FROM spool_use WHERE run=? AND spool=?", (rid, body.spool)
            ).fetchone()
            delta = body.grams - (old[0] if old else 0)
            if delta > spool["grams"]:
                raise HTTPException(
                    409, "Recorded use exceeds the remaining spool weight."
                )
            db.execute(
                "UPDATE workshop_spools SET grams=grams-? WHERE id=?",
                (delta, body.spool),
            )
            db.execute(
                "INSERT OR REPLACE INTO spool_use VALUES(?,?,?,?)",
                (rid, body.spool, body.grams, body.grams * spool["price_kg"] / 1000),
            )
        return {"ok": True}

    @router.get("/{did}/plates/{key}")
    def preview(did: str, key: str):
        data = plate_record(home, did, key)
        with database(home) as db:
            return {**data, "warnings": plates.preflight(db, did, data)}

    @router.post("/{did}/plates/{key}/send")
    def release(did: str, key: str):
        plate_record(home, did, key)
        with database(home) as db:
            if not db.execute(
                "UPDATE transfers SET state='queued',updated=? WHERE id=? AND device=? AND state='staged'",
                (time.time(), key, did),
            ).rowcount:
                raise HTTPException(409, "Plate is no longer staged.")
        return {"ok": True}

    @router.post("/{did}/control")
    def control(did: str, body: Command):
        from .specialist import capabilities

        if not capabilities(home, did)["controls"]:
            raise HTTPException(409, "Wait for the paired collector to reconnect.")
        with database(home) as db:
            db.execute("BEGIN IMMEDIATE")
            check_device(db, did)
            key = actions.queue(
                db, did, body.action, body.plate, body.run, body.filament
            )
        return {"id": key}

    return router
