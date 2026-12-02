"""Short-lived, single-claim requests for the fixed set of printer controls."""

import asyncio
import json
import re
import time
import uuid

from anycubic_lan.client import command_topic
from fastapi import HTTPException

from .adapters import stock_session
from .identity import database
from .transfers import safe_name


def observed(db, device, now):
    rows = db.execute(
        """SELECT metric,value,ts FROM latest WHERE device=? AND origin IS NULL AND quality='observed'
        AND metric IN ('state','job.status','job.task','job.filename')""",
        (device,),
    )
    values, stamps = {}, {}
    for key, value, ts in rows:
        values[key] = json.loads(value) if isinstance(value, str) else value
        stamps[key] = ts
    if not any(-2 <= now - stamps.get(k, 0) < 35 for k in ("state", "job.status")):
        raise HTTPException(409, "Wait for fresh printer readings.")
    return values, stamps


def eligible(db, did, action, now):
    values, stamps = observed(db, did, now)
    phase = values.get("job.status")
    idle = (
        values.get("state") in ("free", "idle")
        and -2 <= now - stamps.get("state", 0) < 35
    )
    if action == "start":
        valid = idle and phase not in ("printing", "paused", "levelling", "preheating")
    else:
        valid = (
            not idle
            and -2 <= now - stamps.get("job.status", 0) < 35
            and (
                phase == "paused"
                if action == "resume"
                else phase == "printing"
                if action == "pause"
                else phase in ("paused", "printing")
            )
        )
    if not valid:
        raise HTTPException(
            409, "This command does not match the current printer state."
        )
    return values


def expire(db, now):
    db.execute(
        "UPDATE printer_actions SET state='expired' WHERE state='queued' AND created<?",
        (now - 20,),
    )
    db.execute(
        "UPDATE printer_actions SET state='unconfirmed' WHERE state='claimed' AND created<?",
        (now - 45,),
    )


def start_details(db, did, preview, source):
    if not preview or source not in ("ace", "external"):
        raise HTTPException(409, "Review the plate and choose its filament source.")
    data = json.loads(preview)
    if not data.get("md5") or not data.get("tools"):
        raise HTTPException(
            409, "Re-stage this plate to verify its file and tool assignments."
        )
    tools = data["tools"]
    if source == "external" and len(tools) != 1:
        raise HTTPException(409, "An external spool needs a single-material plate.")
    mapping = []
    if source == "ace":
        for t in tools:
            candidates = db.execute(
                "SELECT metric,value,ts FROM latest WHERE device=? AND metric LIKE ? AND quality='observed' AND origin IS NULL",
                (did, f"ace.%.slot.{t['index']}.material"),
            ).fetchall()
            if (
                len(candidates) != 1
                or not t["material"]
                or json.loads(candidates[0][1]).casefold() != t["material"].casefold()
                or time.time() - candidates[0][2] > 120
            ):
                raise HTTPException(
                    409,
                    "Refresh ACE readings and match each tool to its loaded material.",
                )
            key = candidates[0][0].rsplit(".", 1)[0]
            colour = db.execute(
                "SELECT value FROM latest WHERE device=? AND metric=?",
                (did, key + ".colour"),
            ).fetchone()

            def rgba(value):
                return (
                    [int(value[i : i + 2], 16) for i in (1, 3, 5)] + [255]
                    if re.fullmatch("#[0-9A-Fa-f]{6}", value or "")
                    else [255] * 4
                )

            mapping.append(
                dict(
                    paint_index=t["index"],
                    ams_index=t["index"],
                    paint_color=rgba(t["colour"][:7]),
                    ams_color=rgba(json.loads(colour[0]) if colour else ""),
                    material_type=t["material"],
                )
            )
    return dict(
        filesize=data["size"],
        md5=data["md5"],
        ams_settings=dict(use_ams=source == "ace", ams_box_mapping=mapping),
    )


def queue(db, did, action, plate=None, expected_run=None, filament=None):
    if action not in ("start", "stop", "pause", "resume"):
        raise HTTPException(422, "Unsupported control.")
    now = time.time()
    expire(db, now)
    values = eligible(db, did, action, now)
    run = db.execute(
        "SELECT id FROM print_runs WHERE device=? AND ended IS NULL", (did,)
    ).fetchone()
    if action != "start" and (not run or expected_run != run[0]):
        raise HTTPException(409, "The selected print is no longer active.")
    if db.execute(
        """SELECT 1 FROM printer_actions WHERE device=? AND
        (state IN ('claimed','queued') OR (created>? AND action=? AND state IN ('sent','unconfirmed')))""",
        (did, now - 20, action),
    ).fetchone():
        raise HTTPException(409, "A recent command is awaiting printer status.")
    start_data = None
    filename = values.get("job.filename")
    if action == "start":
        file = db.execute(
            "SELECT t.name,p.preview FROM transfers t JOIN plates p ON p.transfer=t.id WHERE t.id=? AND t.device=? AND t.state='delivered'",
            (plate, did),
        ).fetchone()
        if not file or not safe_name(file[0]):
            raise HTTPException(409, "Select a delivered plate.")
        filename = file[0]
        start_data = json.dumps(start_details(db, did, file[1], filament))
    return db.execute(
        """INSERT INTO printer_actions(device,action,created,state,run,plate,task,filename,start_data)
        VALUES(?,?,?,'queued',?,?,?,?,?)""",
        (
            did,
            action,
            now,
            run[0] if run else None,
            plate,
            str(values.get("job.task") or ""),
            filename,
            start_data,
        ),
    ).lastrowid


def pending(home):
    with database(home) as db:
        expire(db, time.time())
        return [
            r[0]
            for r in db.execute(
                "SELECT id FROM printer_actions WHERE state='queued' ORDER BY id LIMIT 1"
            )
        ]


def claim(home, key):
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        expire(db, time.time())
        if not db.execute(
            "UPDATE printer_actions SET state='claimed' WHERE id=? AND state='queued'",
            (key,),
        ).rowcount:
            raise HTTPException(409, "Command is no longer pending.")
        return dict(
            db.execute("SELECT * FROM printer_actions WHERE id=?", (key,)).fetchone()
        )


async def send_control(monitor, item):
    device = monitor.devices[item["device"]]
    action = item["action"]
    if (
        action not in ("start", "stop", "pause", "resume")
        or device["source"] != "anycubic-lan"
        or not device["lan_ready"]
    ):
        raise ValueError("Unsupported target")
    async with stock_session(device) as (client, info, credentials):
        if (
            str(info.model_id) != "20025"
            or monitor.states.get(device["id"]) != "receiving"
        ):
            raise ValueError("Printer not ready")
        now = time.time()
        if not -2 <= now - item["created"] < 20:
            raise ValueError("Expired command")
        with database(monitor.home) as db:
            values = eligible(db, device["id"], action, now)
            if db.execute(
                """SELECT 1 FROM events WHERE device=? AND ts>? AND kind IN ('job.task','job.status','state')
                        LIMIT 1""",
                (device["id"], item["created"]),
            ).fetchone():
                raise ValueError("Printer state changed")
        if action != "start" and (
            str(values.get("job.task") or "") != item["task"]
            or values.get("job.filename") != item["filename"]
        ):
            raise ValueError("Different print")
        data = {"taskid": str(values.get("job.task") or "-1")}
        if action == "start":
            if not safe_name(item["filename"]):
                raise ValueError("Invalid delivered file")
            details = json.loads(item["start_data"])
            data = {
                "taskid": "-1",
                "filename": item["filename"],
                "filepath": None,
                "filetype": 1,
                "project_type": 1,
                "task_mode": 1,
                "url": "",
                "md5": details["md5"],
                "filesize": details["filesize"],
                "ams_settings": details["ams_settings"],
            }
        message = {
            "type": "print",
            "action": action,
            "data": data,
            "timestamp": int(now * 1000),
            "msgid": str(uuid.uuid4()),
        }
        topic = command_topic(info.model_id, credentials.device_id, "print")
        if action == "start":
            topic = topic.replace("/web/printer/", "/slicer/printer/", 1)
        await client.publish(topic, json.dumps(message), qos=0)


async def deliver(client, base, monitor, key):
    url = base + "/relay/media/actions/" + str(key)
    async with client.post(url + "/claim", allow_redirects=False) as response:
        response.raise_for_status()
        item = await response.json()
    state = "unconfirmed"
    try:
        await asyncio.wait_for(send_control(monitor, item), 12)
        state = "sent"
    except (ValueError, KeyError, HTTPException):
        state = "refused"
    finally:
        async with client.post(
            url + "/finish", json={"state": state}, allow_redirects=False
        ) as response:
            response.raise_for_status()
