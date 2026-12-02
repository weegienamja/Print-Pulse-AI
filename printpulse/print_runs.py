"""Build durable job records from ordered collector reports, including retained pre-upgrade data."""

import asyncio
import json
import logging
import time
from itertools import groupby

from .identity import database

ACTIVE = {
    "printing",
    "paused",
    "levelling",
    "leveling",
    "preheating",
    "heating",
    "preparing",
}
TERMINAL = {
    "finished",
    "complete",
    "completed",
    "cancelled",
    "canceled",
    "stopped",
    "failed",
    "error",
}
METRICS = {
    "job.status",
    "job.task",
    "job.filename",
    "job.progress",
    "state",
    "bed",
    "nozzle",
    "job.pause_reason",
    "job.error",
}


def line(db, run, did, stamp, detail, notify):
    eid = db.execute(
        "INSERT INTO run_events(run,ts,detail) VALUES(?,?,?)", (run, stamp, detail)
    ).lastrowid
    if (
        notify
        and 0 <= time.time() - stamp <= 90
        and db.execute(
            "SELECT 1 FROM workshop_rules WHERE device=? AND events=1", (did,)
        ).fetchone()
    ):
        db.execute(
            """INSERT OR IGNORE INTO watch_alerts(device,job,category,created,observation,evidence)
                      VALUES(?,?,'printer_event',?,?,'[]')""",
            (did, "event-" + str(eid), stamp, detail),
        )


def allocated(db, rid, did, filename):
    if (
        not filename
        or db.execute("SELECT 1 FROM run_spools WHERE run=?", (rid,)).fetchone()
    ):
        return
    plate = db.execute(
        """SELECT p.preview FROM plates p JOIN transfers t ON t.id=p.transfer
                        WHERE p.device=? AND t.name=? AND t.state='delivered' AND p.preview!=''""",
        (did, filename),
    ).fetchone()
    if not plate:
        return
    tools = json.loads(plate[0])["tools"]
    start = db.execute(
        """SELECT start_data FROM printer_actions WHERE device=? AND filename=?
        AND action='start' AND state IN ('sent','claimed','unconfirmed')
        AND abs(created-(SELECT started FROM print_runs WHERE id=?))<180
        ORDER BY id DESC LIMIT 1""",
        (did, filename, rid),
    ).fetchone()
    source = (
        json.loads(start[0])["ams_settings"]["use_ams"] if start and start[0] else None
    )
    for tool in tools:
        slots = []
        if source is not False:
            slots = db.execute(
                "SELECT id,price_kg FROM workshop_spools WHERE device=? AND slot LIKE ?",
                (did, f"ace.%.slot.{tool['index']}"),
            ).fetchall()
        if source is not True and len(tools) == 1:
            slots.extend(
                db.execute(
                    "SELECT id,price_kg FROM workshop_spools WHERE device=? AND slot='external'",
                    (did,),
                ).fetchall()
            )
        if len(slots) == 1 and tool["grams"] is not None:
            db.execute(
                "INSERT OR IGNORE INTO run_spools VALUES(?,?,?,?,?)",
                (rid, tool["index"], slots[0][0], tool["grams"], slots[0][1]),
            )


def consume(db, did, stamp, fields):
    row = db.execute(
        "SELECT * FROM print_runs WHERE device=? AND ended IS NULL", (did,)
    ).fetchone()
    state = str(fields.get("job.status", "")).lower()
    task = str(fields.get("job.task") or "")
    name = fields.get("job.filename")
    if row and task and row["task"] and task != row["task"] and state in ACTIVE:
        db.execute(
            "UPDATE print_runs SET ended=updated,state='end unobserved' WHERE id=?",
            (row["id"],),
        )
        row = None
    if row is None:
        if state not in ACTIVE:
            return
        rid = db.execute(
            """INSERT INTO print_runs(device,started,updated,task,filename,state)
                            VALUES(?,?,?,?,?,?)""",
            (did, stamp, stamp, task, name, state),
        ).lastrowid
        line(db, rid, did, stamp, "Print first observed · " + state, True)
    else:
        rid = row["id"]
        if (
            state in TERMINAL
            or state == "no active job"
            or (fields.get("state") in ("free", "idle") and state not in ACTIVE)
        ):
            reason = fields.get("job.pause_reason") or fields.get("job.error")
            if reason:
                line(db, rid, did, stamp, str(reason), True)
            end = state if state in TERMINAL else "ended · outcome unreported"
            if state in ("complete", "finished", "completed") or (
                fields.get("job.progress", row["progress"]) == 100
                and state not in ("cancelled", "canceled", "stopped", "failed", "error")
            ):
                if state not in TERMINAL:
                    end = "completed (100% reported)"
                for spool, grams, cost in db.execute(
                    "SELECT spool,sum(grams),sum(grams*price/1000) FROM run_spools WHERE run=? GROUP BY spool",
                    (rid,),
                ):
                    if db.execute(
                        "INSERT OR IGNORE INTO spool_use VALUES(?,?,?,?)",
                        (rid, spool, grams, cost),
                    ).rowcount:
                        db.execute(
                            "UPDATE workshop_spools SET grams=max(0,grams-?) WHERE id=?",
                            (grams, spool),
                        )
            db.execute(
                "UPDATE print_runs SET updated=?,ended=?,state=?,progress=coalesce(?,progress) WHERE id=?",
                (stamp, stamp, end, fields.get("job.progress"), rid),
            )
            line(db, rid, did, stamp, "Print " + end, True)
            return
        if state in ACTIVE and state != row["state"]:
            line(db, rid, did, stamp, "Print " + state, True)
        old_reason = db.execute(
            "SELECT detail FROM run_events WHERE run=? ORDER BY id DESC LIMIT 1", (rid,)
        ).fetchone()
        reason = fields.get("job.pause_reason") or fields.get("job.error")
        if reason and (not old_reason or old_reason[0] != str(reason)):
            line(db, rid, did, stamp, str(reason), True)
    db.execute(
        """UPDATE print_runs SET updated=?, task=coalesce(nullif(?,''),task),
        filename=coalesce(nullif(?,''),filename),progress=coalesce(?,progress),state=coalesce(?,state)
        WHERE id=?""",
        (
            stamp,
            task,
            name,
            fields.get("job.progress"),
            state if state in ACTIVE else None,
            rid,
        ),
    )
    if name:
        allocated(db, rid, did, name)
    if "nozzle" in fields or "bed" in fields:
        db.execute(
            """INSERT INTO run_trace VALUES(?,?,?,?) ON CONFLICT(run,minute) DO UPDATE SET
            nozzle=coalesce(excluded.nozzle,nozzle),bed=coalesce(excluded.bed,bed)""",
            (rid, int(stamp) // 60, fields.get("nozzle"), fields.get("bed")),
        )


def index_page(home):
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        offset = db.execute("SELECT report FROM run_cursor").fetchone()[0]
        page = db.execute(
            "SELECT id FROM reports WHERE id>? ORDER BY id LIMIT 300", (offset,)
        ).fetchall()
        if not page:
            return False
        high = page[-1][0]
        readings = db.execute(
            """SELECT report_id,device,ts,metric,value FROM samples
            WHERE report_id>? AND report_id<=? AND origin IS NULL AND quality='observed'
            ORDER BY report_id,id""",
            (offset, high),
        )
        for _, items in groupby(readings, key=lambda r: r[0]):
            rows = list(items)
            fields = {
                r[3]: json.loads(r[4]) if isinstance(r[4], str) else r[4]
                for r in rows
                if r[3] in METRICS
            }
            if fields:
                consume(db, rows[0][1], rows[0][2], fields)
        db.execute("UPDATE run_cursor SET report=?", (high,))
        return len(page) == 300


async def run(home):
    while True:
        try:
            more = await asyncio.to_thread(index_page, home)
        except Exception:
            logging.getLogger(__name__).exception("Print history indexing delayed")
            more = False
        await asyncio.sleep(0.05 if more else 3)
