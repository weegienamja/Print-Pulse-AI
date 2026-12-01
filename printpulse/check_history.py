"""Private, printer-scoped history of automated camera inspections."""

import shutil
import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Response
from .identity import database

FRAME_LIMIT = 32 * 1024 * 1024
FRAME_LIFETIME = 30 * 86400
MIN_FREE = 64 * 1024 * 1024
PAGE_SIZE = 8


def price_factor(timestamp):
    # DeepSeek's published weekday UTC windows. Holiday discounts can reduce a peak estimate.
    utc = datetime.fromtimestamp(timestamp, timezone.utc)
    peak = utc.weekday() < 5 and (1 <= utc.hour < 4 or 6 <= utc.hour < 10)
    return 1.0 if peak else 0.5


def prune(db, now):
    db.execute("DELETE FROM camera_frames WHERE captured <= ?", (now - FRAME_LIFETIME,))
    db.execute(
        """DELETE FROM camera_frames WHERE call_id IN (
        SELECT call_id FROM (
            SELECT call_id, SUM(bytes) OVER (ORDER BY call_id DESC) AS running_bytes
            FROM camera_frames
        ) WHERE running_bytes > ?
    )""",
        (FRAME_LIMIT,),
    )


def start(db, home, call_id, device, job, captured, follow_up, jpeg):
    db.execute(
        """INSERT INTO camera_checks(call_id,device,job,captured,follow_up,price_factor)
        VALUES(?,?,?,?,?,?)""",
        (call_id, device, job, captured, follow_up, price_factor(captured)),
    )
    if shutil.disk_usage(home).free >= MIN_FREE and len(jpeg) <= FRAME_LIMIT:
        db.execute(
            "INSERT INTO camera_frames VALUES(?,?,?,?)",
            (call_id, captured, len(jpeg), jpeg),
        )
        prune(db, captured)


def routes(home):
    router = APIRouter()

    @router.get("/api/watch/checks/{device}")
    def checks(
        device: str, before: int | None = Query(default=None, ge=1, le=2**63 - 1)
    ):
        with database(home) as db:
            rows = db.execute(
                """SELECT h.call_id AS id,h.captured,h.follow_up,h.category,h.observation,
                c.status AS billing_status,c.input_tokens,c.output_tokens,c.cached_tokens,
                CASE WHEN c.status='complete' THEN c.estimate*h.price_factor
                     WHEN c.status='failed' AND c.estimate=0 THEN 0 END AS estimated_usd,
                EXISTS(SELECT 1 FROM camera_frames f WHERE f.call_id=h.call_id AND f.captured>?) AS has_image
                FROM camera_checks h JOIN provider_calls c ON c.id=h.call_id
                WHERE h.device=? AND h.call_id<? ORDER BY h.call_id DESC LIMIT ?""",
                (
                    time.time() - FRAME_LIFETIME,
                    device,
                    before or 2**63 - 1,
                    PAGE_SIZE + 1,
                ),
            ).fetchall()
        return {
            "items": [dict(r) for r in rows[:PAGE_SIZE]],
            "before": rows[PAGE_SIZE - 1]["id"] if len(rows) > PAGE_SIZE else None,
        }

    @router.get("/api/watch/checks/{device}/{call_id}/image")
    def image(device: str, call_id: int):
        if not 0 < call_id < 2**63:
            raise HTTPException(404, "Camera image unavailable.")
        with database(home) as db:
            row = db.execute(
                """SELECT f.jpeg FROM camera_frames f JOIN camera_checks h USING(call_id)
                WHERE h.device=? AND f.call_id=? AND f.captured>?""",
                (device, call_id, time.time() - FRAME_LIFETIME),
            ).fetchone()
        if not row:
            raise HTTPException(404, "Camera image unavailable.")
        return Response(row[0], media_type="image/jpeg")

    return router
