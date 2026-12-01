import asyncio
import json
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from printpulse import identity, print_watch as watch, workspace
from printpulse.normalize import Batch
from printpulse.storage import Store
from printpulse.web import make_app


@pytest.fixture
def printer(tmp_path, monkeypatch):
    store = Store(tmp_path / "telemetry.sqlite3")
    did = store.register(
        "fixture", "Fixture printer", "anycubic-lan", "192.0.2.1", 10, 1, True
    )["id"]
    now = time.time()
    batch = Batch("fixture", {})
    for key, value in [
        ("job.status", "printing"),
        ("job.task", "test-task"),
        ("state", "busy"),
        ("nozzle", 210),
        ("bed", 60),
    ]:
        batch.put(key, value)
    store.append(did, batch, now)
    with identity.database(tmp_path) as db:
        db.execute(
            "UPDATE relay_cursor SET seen=?,states=?",
            (now, json.dumps({did: "receiving"})),
        )
        db.execute("INSERT INTO watch_rules(device,enabled) VALUES(?,1)", (did,))
        db.execute(
            "UPDATE provider_settings SET secret=?,enabled=1,models=?,daily=1,monthly=3",
            (b"test fixture", json.dumps([watch.PRO, watch.FLASH])),
        )
    monkeypatch.setattr(identity, "unprotect", lambda _: b"fixture")
    yield did
    store.engine.dispose()


async def camera(_):
    return b"fixture frame"


def test_two_frames_one_alert_shared_evidence_and_budget(
    tmp_path, printer, monkeypatch
):
    did = printer
    calls = []

    class Provider:
        def __init__(self, _):
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(create=self.complete)
            )

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def complete(self, **args):
            calls.append(args)
            text = json.dumps(
                {"category": "spaghetti", "observation": "Loose loops on the plate."}
            )
            if args["model"] == watch.PRO:
                text = "The nozzle reading was 210 °C. Check adhesion."
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
                usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20),
            )

    monkeypatch.setattr(workspace, "provider", Provider)
    now = time.time()
    with ThreadPoolExecutor(2) as pool:
        tickets = [
            ticket
            for ticket in pool.map(lambda _: watch.claim(tmp_path, did, now), range(2))
            if ticket
        ]
    assert len(tickets) == 1
    asyncio.run(watch.inspect(tmp_path, did, *tickets[0], camera))
    with identity.database(tmp_path) as db:
        assert db.execute("SELECT count(*) FROM watch_alerts").fetchone()[0] == 0
        due = db.execute("SELECT due FROM watch_rules").fetchone()[0]
        assert 29 < due - now < 32
    assert watch.claim(tmp_path, did, now + 10) is None
    asyncio.run(
        watch.inspect(tmp_path, did, *watch.claim(tmp_path, did, due + 0.01), camera)
    )
    assert [c["model"] for c in calls] == [watch.FLASH, watch.FLASH, watch.PRO]
    assert calls[0]["messages"][1]["content"][1]["image_url"]["detail"] == "low"
    diagnosis = json.loads(calls[-1]["messages"][1]["content"])
    assert len(diagnosis["visual_observations"]) == 2
    assert any(
        r["metric"] == "nozzle" and r["value"] == 210 for r in diagnosis["readings"]
    )
    with identity.database(tmp_path) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM provider_calls WHERE status='complete' AND estimate>0"
            ).fetchone()[0]
            == 3
        )
        assert (
            db.execute("SELECT diagnosis FROM watch_alerts")
            .fetchone()[0]
            .startswith("The nozzle")
        )
        assert (
            "frame" not in db.execute("SELECT evidence FROM watch_alerts").fetchone()[0]
        )
    assert (
        watch.record(
            tmp_path,
            did,
            tickets[0][0],
            None,
            watch.Finding(category="spaghetti", observation="Again"),
            time.time(),
        )
        is None
    )
    # The same persisted alert is returned to Android and desktop, with the same acknowledgement.
    monkeypatch.setenv("PRINTPULSE_PUBLIC_HOST", "fixture.example")
    identity.sign_in(tmp_path, "fixture", "long-test-passphrase", True)
    with TestClient(make_app(tmp_path), base_url="https://fixture.example") as client:
        assert client.get("/api/watch/alerts").status_code == 401
        assert client.post(
            "/api/account/login",
            json={"username": "fixture", "password": "long-test-passphrase"},
        ).is_success
        row = client.get("/api/watch/alerts").json()[0]
        assert row["evidence"] == diagnosis["readings"]
        assert client.get("/api/watch/alerts?after=0").json()[0]["id"] == row["id"]
        assert client.post(f"/api/watch/alerts/{row['id']}/ack", json={}).is_success
        assert client.get("/api/watch/alerts").json()[0]["acknowledged"] == 1
        assert client.get(f"/api/watch/alerts?after={row['id']}").json() == []


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE latest SET value='\"paused\"' WHERE metric='job.status'",
        "UPDATE latest SET value='\"no active job\"' WHERE metric='job.status'",
        "UPDATE latest SET value='\"free\"' WHERE metric='state'",
        "UPDATE latest SET ts=0 WHERE metric='job.status'",
        "UPDATE latest SET origin='fixture' WHERE metric='job.status'",
        "UPDATE devices SET source='demo'",
        "UPDATE relay_cursor SET seen=0",
        "UPDATE relay_cursor SET states='{}'",
        "UPDATE provider_settings SET daily=0",
        "UPDATE provider_settings SET enabled=0",
        "UPDATE watch_rules SET enabled=0",
    ],
)
def test_no_capture_or_charges_when_ineligible(tmp_path, printer, sql):
    with identity.database(tmp_path) as db:
        db.execute(sql)
    assert watch.claim(tmp_path, printer, time.time()) is None
    with identity.database(tmp_path) as db:
        assert db.execute("SELECT count(*) FROM provider_calls").fetchone()[0] == 0


def test_frame_failure_and_stop_during_capture(tmp_path, printer):
    ticket = watch.claim(tmp_path, printer, time.time())

    async def missing(did):
        raise TimeoutError()

    asyncio.run(watch.inspect(tmp_path, printer, *ticket, missing))

    async def ending(did):
        with identity.database(tmp_path) as db:
            db.execute("UPDATE latest SET value='\"paused\"' WHERE metric='job.status'")
        return b"fixture"

    asyncio.run(watch.inspect(tmp_path, printer, *ticket, ending))
    with identity.database(tmp_path) as db:
        assert db.execute("SELECT count(*) FROM provider_calls").fetchone()[0] == 0
        assert (
            "No usable camera"
            in db.execute("SELECT note FROM watch_rules").fetchone()[0]
        )


def test_unconfirmed_fault_and_pro_budget_failure(tmp_path, printer, monkeypatch):
    job, _ = watch.claim(tmp_path, printer, time.time())
    first = watch.Finding(category="spaghetti", observation="Loose loops")
    changed = watch.Finding(category="detached_part", observation="Part lifted")
    assert watch.record(tmp_path, printer, job, first, changed, time.time()) is None

    async def model(home, model, *args):
        if model == watch.PRO:
            raise watch.HTTPException(409, "AI spending limit")
        return first.model_dump_json()

    monkeypatch.setattr(watch, "model_call", model)
    asyncio.run(watch.inspect(tmp_path, printer, job, first, camera))
    with identity.database(tmp_path) as db:
        alert = db.execute("SELECT diagnosis FROM watch_alerts").fetchone()
        assert "spending limit" in alert[0]


@pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="FFmpeg is a hosted runtime dependency"
)
def test_synthetic_flv_decodes_to_small_frame():
    data = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=blue:size=1280x720",
            "-frames:v",
            "3",
            "-c:v",
            "libx264",
            "-f",
            "flv",
            "pipe:1",
        ]
    )
    jpeg = watch.jpeg_from_flv(data)
    assert (
        jpeg.startswith(b"\xff\xd8")
        and jpeg.endswith(b"\xff\xd9")
        and len(jpeg) < 256 * 1024
    )
