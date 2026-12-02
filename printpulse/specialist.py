"""Optional local detector, timelapse capture and close-up first-layer reports."""

import asyncio
import contextlib
import io
import json
import logging
import os
import secrets
import shutil
import time
from pathlib import Path

import aiohttp
from aiohttp import web

from . import actions, child_process, check_history, print_watch, workspace
from .identity import database
from .measurements import jpeg as clean_jpeg


class Bridge:
    def __init__(self):
        self.seen = 0
        self.camera = ""
        self.slicer = False
        self.local_model = False
        self.detections = {}
        self.requests = {}

    def heartbeat(self, headers):
        if headers.get("X-PrintPulse-Workshop") == "1":
            self.seen = time.monotonic()
            self.camera = headers.get("X-PrintPulse-Nozzle", "")[:64]
            self.slicer = headers.get("X-PrintPulse-Slicer") == "1"
            self.local_model = headers.get("X-PrintPulse-Detector") == "1"

    async def evaluate(self, image):
        if not self.local_model or time.monotonic() - self.seen > 16:
            raise RuntimeError("Home detector offline")
        key = secrets.token_hex(16)
        future = asyncio.get_running_loop().create_future()
        self.detections[key] = (image, future)
        try:
            return await asyncio.wait_for(future, 35)
        finally:
            self.detections.pop(key, None)

    async def closeup(self, did):
        if not self.camera or self.camera != did or time.monotonic() - self.seen > 15:
            raise RuntimeError("No nozzle camera connected")
        key = secrets.token_hex(16)
        future = asyncio.get_running_loop().create_future()
        self.requests[key] = (did, future)
        try:
            return await asyncio.wait_for(future, 18)
        finally:
            self.requests.pop(key, None)


bridges = {}


def bridge(home):
    return bridges.setdefault(str(home), Bridge())


def capabilities(home, did):
    b = bridge(home)
    online = bool(b.seen and time.monotonic() - b.seen < 16)
    return dict(
        controls=online,
        nozzle=online and b.camera == did,
        slicer=online and b.slicer,
        detector=(online and b.local_model)
        or bool(os.environ.get("PRINTPULSE_OBICO_URL")),
    )


async def detect(image):
    """Serve a single temporary loopback frame to an operator-configured Obico ML API."""
    url = os.environ["PRINTPULSE_OBICO_URL"].rstrip("/") + "/p/"
    token = os.environ.get("PRINTPULSE_OBICO_TOKEN")
    callback = web.Application()
    key = secrets.token_urlsafe(24)

    async def read(_):
        return web.Response(body=image, content_type="image/jpeg")

    callback.router.add_get("/" + key, read)
    runner = web.AppRunner(callback, access_log=None)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=12), trust_env=False
        ) as client:
            async with client.get(
                url,
                params={"img": f"http://127.0.0.1:{port}/{key}"},
                headers={"Authorization": "Bearer " + token} if token else {},
                allow_redirects=False,
            ) as res:
                res.raise_for_status()
                data = await res.json()
        detections = data["detections"]
        if not isinstance(detections, list):
            raise ValueError("Invalid detector response")
        scores = [
            float(d[1]) for d in detections if isinstance(d, list) and len(d) >= 2
        ]
        if any(not 0 <= n <= 1 for n in scores):
            raise ValueError("Unsupported detector confidence")
        return max(scores, default=0.0)
    finally:
        await runner.cleanup()


async def grab_nozzle(client, base, item):
    if os.getenv("PRINTPULSE_NOZZLE_DEVICE") != item["device"]:
        return
    source = os.getenv("PRINTPULSE_NOZZLE_CAMERA")
    if not source:
        return
    driver = "dshow" if os.name == "nt" else "v4l2"
    args = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-f",
        driver,
        "-i",
        source,
        "-frames:v",
        "1",
        "-vf",
        "scale=640:-2",
        "-c:v",
        "mjpeg",
        "-f",
        "image2pipe",
        "pipe:1",
    ]
    raw = await child_process.run(args, 8, capture=True)
    if raw and len(raw) < 1024**2:
        async with client.put(
            base + "/relay/media/nozzle/" + item["id"], data=raw, allow_redirects=False
        ) as res:
            res.raise_for_status()


def maybe_pause(db, did, rid):
    if db.execute(
        "SELECT 1 FROM workshop_rules WHERE device=? AND autopause=1", (did,)
    ).fetchone():
        from fastapi import HTTPException

        with contextlib.suppress(HTTPException):
            actions.queue(db, did, "pause", expected_run=rid)


def save(home, rid, did, source, result, score, image):
    now = time.time()
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            "SELECT 1 FROM print_runs WHERE id=? AND device=? AND ended IS NULL",
            (rid, did),
        ).fetchone():
            return
        db.execute(
            "INSERT INTO visual_checks(run,ts,source,result,score,jpeg) VALUES(?,?,?,?,?,?)",
            (
                rid,
                now,
                source,
                result,
                score,
                image if shutil.disk_usage(home).free > 96 * 1024**2 else None,
            ),
        )
        db.execute(
            """UPDATE visual_checks SET jpeg=NULL WHERE jpeg IS NOT NULL AND
            (ts<? OR id IN (SELECT id FROM (SELECT id,sum(length(jpeg)) OVER(ORDER BY id DESC) bytes
            FROM visual_checks WHERE jpeg IS NOT NULL) WHERE bytes>?))""",
            (now - 30 * 86400, 32 * 1024**2),
        )
        if source == "Local detector" and score >= 0.75:
            last = db.execute(
                "SELECT score,ts FROM visual_checks WHERE run=? AND source=? ORDER BY id DESC LIMIT 1 OFFSET 1",
                (rid, source),
            ).fetchone()
            if last and last[0] >= 0.75 and now - last[1] <= 150:
                inserted = db.execute(
                    """INSERT OR IGNORE INTO watch_alerts(device,job,category,created,observation,evidence)
                    VALUES(?,?,'local_detector',?,?,'[]')""",
                    (
                        did,
                        "run-" + str(rid),
                        now,
                        "Two local detector frames flagged possible spaghetti.",
                    ),
                ).rowcount
                if inserted:
                    maybe_pause(db, did, rid)


async def first_report(home, did, image):
    prompt = "Inspect this close-up of a 3D printer first layer. Describe visible adhesion, gaps between lines, ridges or nozzle drag. Say inconclusive if visibility is poor. Give one practical check. Do not make commands. Under 80 words."
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        reservation = workspace.reserve_in(
            db,
            "First layer",
            model=print_watch.FLASH,
            system=prompt,
            image_tokens=1024,
            max_output=200,
        )
        db.execute(
            "INSERT INTO run_model_cost VALUES(?,?,?)",
            (reservation[0], did, time.time()),
        )
    result = await print_watch.request_model(
        home,
        reservation,
        prompt,
        "Return a JSON object with one string named observation.",
        200,
        image,
    )
    with database(home) as db:
        workspace.settle(db, reservation[0], reservation[1], result.usage)
    return str(json.loads(print_watch.response_text(result))["observation"])[:800]


async def run(home, snapshot):
    while True:
        try:
            now = time.time()
            with database(home) as db:
                active = [
                    dict(r)
                    for r in db.execute(
                        """SELECT p.id,p.device,w.detector,w.first_layer,w.timelapse
                  FROM print_runs p JOIN workshop_rules w USING(device) WHERE p.ended IS NULL AND p.updated>?
                  AND (w.detector OR w.first_layer OR w.timelapse)""",
                        (now - 45,),
                    )
                ]
            for r in active:
                did, rid = r["device"], r["id"]
                with database(home) as db:
                    if not print_watch.active_job(db, did, now):
                        continue
                    recent = dict(
                        db.execute(
                            "SELECT source,max(ts) FROM visual_checks WHERE run=? GROUP BY source",
                            (rid,),
                        )
                    )
                    layer = db.execute(
                        "SELECT value,ts FROM latest WHERE device=? AND metric='job.current_layer'",
                        (did,),
                    ).fetchone()
                if (
                    r["first_layer"]
                    and "First layer" not in recent
                    and layer
                    and now - layer[1] < 45
                    and str(layer[0]) in ("0", "1")
                    and capabilities(home, did)["nozzle"]
                ):
                    img = await bridge(home).closeup(did)
                    try:
                        report = await first_report(home, did, img)
                    except Exception:
                        report = (
                            "Analysis unavailable. Inspect the saved first-layer image."
                        )
                    save(home, rid, did, "First layer", report, None, img)
                local = r["detector"] and capabilities(home, did)["detector"]
                source = "Local detector" if local else "Timelapse"
                if (local or r["timelapse"]) and now - recent.get(source, 0) >= 60:
                    img = await snapshot(did)
                    score = None
                    if local:
                        score = await (
                            detect(img)
                            if os.environ.get("PRINTPULSE_OBICO_URL")
                            else bridge(home).evaluate(img)
                        )
                    result = (
                        (
                            "Possible spaghetti"
                            if score >= 0.75
                            else "Below alert threshold"
                        )
                        if local
                        else "Scheduled frame"
                    )
                    save(home, rid, did, source, result, score, img)
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "Workshop capture delayed (%s)", type(exc).__name__
            )
        await asyncio.sleep(10)
