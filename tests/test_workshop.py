import asyncio
from contextlib import asynccontextmanager
import io
import json
import math
import secrets
import time
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from printpulse import (
    actions,
    identity,
    measurements,
    print_runs,
    slicing,
    specialist,
    transfers,
)
from printpulse.normalize import Batch
from printpulse.storage import Store
from printpulse.web import make_app


@pytest.fixture
def printer(tmp_path):
    store = Store(tmp_path / "telemetry.sqlite3")
    device = store.register(
        "workshop-fixture", "Test printer", "anycubic-lan", "192.0.2.1", 10, 1, True
    )
    yield store, device
    store.engine.dispose()


def append(store, did, ts, **metrics):
    batch = Batch("fixture", {})
    for k, v in metrics.items():
        batch.put(k, v, "fixture")
    store.append(did, batch, ts)


def test_history_separates_reprints_and_catches_up_without_old_notifications(
    tmp_path, printer
):
    store, dev = printer
    did = dev["id"]
    now = time.time()
    with identity.database(tmp_path) as db:
        db.execute("insert into workshop_rules(device,events) values(?,1)", (did,))
    for i, phase in enumerate(
        ["printing", "paused", "printing", "finished", "printing", "stopped"]
    ):
        append(
            store,
            did,
            now - 300 + i * 30,
            **{
                "job.status": phase,
                "job.task": str(1 if i < 4 else 2),
                "job.filename": "sample.gcode",
                "job.progress": 100 if phase == "finished" else 42,
                "nozzle": 210 + i,
                "bed": 60,
            },
        )
    for _ in range(2):
        print_runs.index_page(tmp_path)
    with identity.database(tmp_path) as db:
        rows = db.execute(
            "select filename,state,progress from print_runs order by id"
        ).fetchall()
        assert [tuple(r) for r in rows] == [
            ("sample.gcode", "finished", 100),
            ("sample.gcode", "stopped", 42),
        ]
        assert db.execute("select count(*) from run_trace").fetchone()[0] >= 2
        assert db.execute("select count(*) from watch_alerts").fetchone()[0] == 0


def test_control_is_single_claim_and_rechecks_local_print(
    tmp_path, printer, monkeypatch
):
    store, dev = printer
    did = dev["id"]
    append(
        store,
        did,
        time.time() - 1,
        **{
            "state": "busy",
            "job.status": "printing",
            "job.task": "t",
            "job.filename": "a.gcode",
        },
    )
    print_runs.index_page(tmp_path)
    with identity.database(tmp_path) as db:
        rid = db.execute("select id from print_runs").fetchone()[0]
        with pytest.raises(HTTPException):
            actions.queue(db, did, "stop", expected_run=rid + 1)
        key = actions.queue(db, did, "pause", expected_run=rid)
    item = actions.claim(tmp_path, key)
    with pytest.raises(HTTPException):
        actions.claim(tmp_path, key)
    messages = []

    class Fake:
        async def publish(self, topic, body, qos):
            messages.append((topic, json.loads(body), qos))

    @asynccontextmanager
    async def session(_):
        yield (
            Fake(),
            SimpleNamespace(model_id="20025"),
            SimpleNamespace(device_id="test-device"),
        )

    monkeypatch.setattr(actions, "stock_session", session)
    monitor = SimpleNamespace(
        home=tmp_path, devices={did: dev}, states={did: "receiving"}
    )
    asyncio.run(actions.send_control(monitor, item))
    assert (
        len(messages) == 1
        and messages[0][1]["action"] == "pause"
        and messages[0][1]["data"]["taskid"] == "t"
    )
    append(store, did, time.time(), **{"job.status": "paused"})
    with pytest.raises((HTTPException, ValueError)):
        asyncio.run(actions.send_control(monitor, item))
    assert len(messages) == 1
    with identity.database(tmp_path) as db:
        actions.expire(db, time.time() + 50)
        assert (
            db.execute("select state from printer_actions").fetchone()[0]
            == "unconfirmed"
        )


def test_two_local_detections_one_alert_optional_pause(tmp_path, printer):
    store, dev = printer
    did = dev["id"]
    append(
        store,
        did,
        time.time(),
        **{"job.status": "printing", "job.task": "task", "state": "busy"},
    )
    print_runs.index_page(tmp_path)
    with identity.database(tmp_path) as db:
        rid = db.execute("select id from print_runs").fetchone()[0]
        db.execute(
            "insert into workshop_rules(device,detector,autopause) values(?,1,1)",
            (did,),
        )
    for i, score in enumerate([0.90, 0.10, 0.83, 0.87, 0.94]):
        specialist.save(tmp_path, rid, did, "Local detector", "Fixture", score, None)
        with identity.database(tmp_path) as db:
            assert db.execute("select count(*) from printer_actions").fetchone()[
                0
            ] == int(i >= 3)
    with identity.database(tmp_path) as db:
        assert db.execute("select count(*) from watch_alerts").fetchone()[0] == 1
        assert db.execute("select count(*) from provider_calls").fetchone()[0] == 0


def test_owner_plate_spool_and_relay_boundaries(tmp_path, printer, monkeypatch):
    store, dev = printer
    did = dev["id"]
    base = "/api/shop/" + did
    token = secrets.token_urlsafe(40)
    password = secrets.token_hex(16)
    (tmp_path / "collector").write_text(token)
    identity.sign_in(tmp_path, "tester", password, True)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("PRINTPULSE_PUBLIC_HOST", "fixture.example")
    with TestClient(make_app(tmp_path), base_url="https://fixture.example") as pc:
        assert pc.get(base).status_code == 401
        assert pc.get("/relay/media/detection/test").status_code == 401
        assert pc.post(
            "/api/account/login", json={"username": "tester", "password": password}
        ).is_success
        assert pc.get(base).is_success
        assert (
            pc.post(base + "/control", json={"action": "pause", "run": 1}).status_code
            == 409
        )
        relay = {
            "Authorization": "Bearer " + token,
            "X-PrintPulse-Workshop": "1",
            "X-PrintPulse-Slicer": "1",
        }
        assert pc.get("/relay/media/work", headers=relay).is_success
        assert (
            pc.put(base + "/model?name=test.stl", content=b"garbage").status_code == 422
        )
        stl = b"solid fixture\nfacet normal 0 0 1\nendsolid fixture\n"
        key = pc.put(base + "/model?name=test.stl", content=stl).json()["id"]
        target = "/relay/media/slice/" + key
        assert pc.post(target + "/claim").status_code == 401
        assert pc.post(target + "/claim", headers=relay).is_success
        assert pc.post(target + "/claim", headers=relay).status_code == 409
        assert pc.get(target, headers=relay).content == stl
        assert pc.post(target + "/failed", headers=relay).is_success
        gcode = b"; printer_model = Anycubic Kobra S1\n; filament_type = PLA\n; filament used [g] = 8.5\n;LAYER_CHANGE\nM83\nG1 X10 Y12 E0.5\n"
        staged = pc.post(
            "/api/media/" + did + "/files",
            json={"name": "qa.gcode", "size": len(gcode), "review": True},
        ).json()
        key = staged["id"]
        assert (
            pc.put(
                "/api/media/uploads/" + key + "?offset=0",
                content=gcode,
                headers={"Content-Type": "application/octet-stream"},
            ).json()["state"]
            == "staged"
        )
        assert key not in pc.get("/relay/media/work", headers=relay).json()["files"]
        p = base + "/plates/" + key
        result = pc.get(p).json()
        assert (
            result["tools"][0]["grams"] == 8.5
            and result["layers"]
            and result["warnings"]
        )
        assert pc.post(p + "/send", json={}).is_success
        assert pc.post(p + "/send", json={}).status_code == 409
        transfers.claim(tmp_path, key)
        transfers.finish(tmp_path, key, "delivered")
        append(
            store, did, time.time(), **{"state": "free", "job.status": "no active job"}
        )
        assert (
            pc.post(
                base + "/control", json={"action": "start", "plate": key}
            ).status_code
            == 409
        )
        queued = pc.post(
            base + "/control",
            json={"action": "start", "plate": key, "filament": "external"},
        )
        assert queued.is_success
        receipt = actions.claim(tmp_path, queued.json()["id"])
        assert json.loads(receipt["start_data"])["filesize"] == len(gcode)
        spool = pc.post(
            base + "/spools",
            json={
                "name": "Fixture PLA",
                "material": "PLA",
                "grams": 500,
                "price_kg": 20,
                "colour": "#005566",
            },
        ).json()["id"]
        assert pc.post(
            f"{base}/spools/{spool}/slot", json={"slot": "external"}
        ).is_success
        assert pc.get(f"{base}/spools/{spool}/label.png").content.startswith(b"\x89PNG")
        for i, phase in enumerate(("printing", "finished")):
            append(
                store,
                did,
                time.time() + i,
                **{"job.status": phase, "job.filename": staged["name"]},
            )
        print_runs.index_page(tmp_path)
        rid = pc.get(base).json()["runs"][0]["id"]
        run = f"{base}/runs/{rid}"
        detail = pc.get(run).json()
        assert detail["usage"][0]["cost"] == pytest.approx(0.17)
        for _ in range(2):
            assert pc.post(
                run + "/usage", json={"spool": spool, "grams": 10}
            ).is_success
        assert pc.get(base).json()["spools"][0]["grams"] == 490
        image = io.BytesIO()
        Image.new("RGB", (20, 20), "blue").save(image, format="PNG")
        assert pc.put(run + "/photo", content=image.getvalue()).is_success
        assert pc.get(run + "/photo").content.startswith(b"\xff\xd8")
        assert pc.post(
            run + "/notes", json={"text": "Corner lines are fainter"}
        ).is_success
        assert pc.get(run).json()["run"]["notes"] == "Corner lines are fainter"


def test_resonance_finds_known_peak_and_handles_missing_signal():
    csv = "time,accel_x,accel_y,accel_z\n" + "".join(
        f"{i / 500},{math.sin(i * 2 * math.pi * 42 / 500)},0,0\n" for i in range(2000)
    )
    r = measurements.resonance(csv.encode())
    assert (
        r["peaks"] == {"X": pytest.approx(42, abs=0.3), "Y": None, "Z": None}
        and len(r["points"]) <= 200
    )
    with pytest.raises(HTTPException):
        measurements.resonance(b"freq,psd_x,psd_y,psd_z\nnot-valid")
