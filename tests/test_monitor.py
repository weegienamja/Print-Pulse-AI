import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from printpulse import adapters
from printpulse.adapters import ConnectionIssue, DeviceInfo, StockLAN, private_host, request_reports
from printpulse.network import mac_identity, measure
from printpulse.normalize import normalise
from printpulse.storage import Store, reports, samples
from printpulse.web import make_app

def registered(s, identity="unit-a"):
    return s.register(identity, "Fixture", "anycubic-lan", "192.168.1.22", 5, 30)


def test_wait_for_confirmed_lan_mode(tmp_path, monkeypatch):
    from printpulse import web
    from printpulse.service import Monitor
    store = Store(tmp_path/"telemetry.sqlite3")
    saved = registered(store)
    store.engine.dispose()
    worker = AsyncMock()
    monkeypatch.setattr(Monitor, "run_device", worker)
    probe = AsyncMock()
    monkeypatch.setattr(web, "probe", probe)
    endpoint = "/api/printers/" + saved["id"] + "/connect"
    with TestClient(make_app(tmp_path), base_url="http://127.0.0.1") as client:
        client.post("/api/account/create", json={"username":"tester","password":"fixture-passphrase-only"})
        assert client.get("/api/printers").json()[0]["connection"] == "Waiting for LAN mode"
        worker.assert_not_called()
        probe.assert_not_called()
        for mode, identity, expected in [("cloud","unit-a",409),("lan","unit-b",409),("lan","unit-a",200)]:
            probe.return_value = DeviceInfo(saved["host"],"Fixture",mode,identity,10)
            assert client.post(endpoint,json={}).status_code == expected
            if expected == 409:
                worker.assert_not_called()
        worker.assert_called_once()
    reopened = Store(tmp_path/"telemetry.sqlite3")
    assert reopened.devices()[0]["lan_ready"] == 1
    reopened.engine.dispose()

def packet(kind, data, **extra):
    return normalise({"type": kind, "action":"query", "state":"done", "data":data, **extra})

@pytest.mark.parametrize("host", ["8.8.8.8", "127.0.0.1", "localhost", "169.254.169.254", "::1", "10.0.1.2/path"])
def test_private_destinations(host):
    with pytest.raises(ValueError):
        private_host(host)

def test_pending_lan_request_survives_restart_and_rechecks_identity(tmp_path, monkeypatch):
    from printpulse import service, web
    store = Store(tmp_path/"telemetry.sqlite3")
    d = registered(store)
    store.engine.dispose()
    worker = AsyncMock()
    monkeypatch.setattr(service.Monitor, "run_device", worker)
    monkeypatch.setattr(web, "probe", AsyncMock(side_effect=ConnectionIssue("not ready")))
    probe = AsyncMock(return_value=DeviceInfo(d["host"],"Fixture","lan","other-device",2))
    monkeypatch.setattr(service, "probe", probe)
    with TestClient(make_app(tmp_path),base_url="http://127.0.0.1") as c:
        c.post("/api/account/create",json={"username":"tester","password":"fixture-passphrase-only"})
        assert c.post("/api/printers/"+d["id"]+"/connect",json={}).json()["lan_ready"] == 0
        for _ in range(30):
            if "different printer" in c.get("/api/printers").json()[0]["connection"]:
                break
            time.sleep(.02)
        assert "different printer" in c.get("/api/printers").json()[0]["connection"]
        worker.assert_not_called()
    probe.return_value=DeviceInfo(d["host"],"Fixture","lan",d["identity"],2)
    with TestClient(make_app(tmp_path),base_url="http://127.0.0.1"):
        for _ in range(40):
            if worker.await_count:
                break
            time.sleep(.02)
        worker.assert_awaited_once()
    reopened = Store(tmp_path/"telemetry.sqlite3")
    assert [(x["lan_ready"],x["lan_requested"]) for x in reopened.devices()] == [(1,0)]
    reopened.engine.dispose()


def test_same_device_multiple_registration(tmp_path):
    s = Store(tmp_path/"t.db")
    first = registered(s)
    assert first["id"] == s.register("unit-a", "Printer", "anycubic-lan", "192.168.1.33", 20, 7)["id"]
    assert s.devices()[0]["host"] == "192.168.1.33"
    assert registered(s, "unit-b")["id"] != first["id"]
    s.engine.dispose()

def test_partial_updates_redaction_storage_and_restart(tmp_path):
    path = tmp_path/"t.db"
    s = Store(path)
    d = registered(s)
    ts = time.time()
    info = packet("info", {"temp":{"curr_nozzle_temp":0,"target_nozzle_temp":0}, "version":"2.7.2.7",
                           "urls":{"rtspUrl":"http://example.invalid/?token=secret-fixture","fileUploadurl":"secret-fixture"},
                           "printerName":"secret-fixture", "cn":"secret-fixture","state":"free"})
    s.append(d["id"], info, ts-90)
    s.append(d["id"], packet("fan", {"fan_speed_pct":50}), ts)
    with s.engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
    s.engine.dispose()
    s = Store(path)
    v = s.view(d, "receiving")
    assert v["metrics"]["nozzle"]["value"] == 0
    assert v["metrics"]["nozzle"]["ts"] == ts-90
    assert v["metrics"]["nozzle"]["quality"] == "stale"
    assert v["metrics"]["fan_speed_pct"]["quality"] == "observed"
    assert v["metrics"]["bed"]["quality"] == "unknown"
    assert "secret-fixture" not in json.dumps(v)
    assert b"secret-fixture" not in path.read_bytes()
    assert s.history(d["id"], d["source"], ts-100, ["nozzle"], 10)[0]["value"] == 0
    s.engine.dispose()

def test_job_and_box_lifecycle_and_fault_codes(tmp_path):
    s=Store(tmp_path/"t.db")
    d=registered(s)
    for part in (
        packet("info",{"state":"busy","project":{"filename":"one.gcode","task_id":8,"curr_layer":50,"print_status":1}}),
        packet("print",{"taskid":8},action="pause",state="failed",code=10409),
        packet("info",{"project":{"task_id":9,"filename":"two.gcode","print_status":1}}),
        packet("multiColorBox",{"multi_color_box":[{"id":1,"temp":30,"humidity":0,"slots":[{"index":0,"type":"PLA"}]}]},action="getInfo"),
    ):
        s.append(d["id"],part,time.time())
    v=s.view(d,"receiving")
    assert v["metrics"]["job.current_layer"]["value"] is None
    assert v["metrics"]["job.filename"]["value"]=="two.gcode"
    assert v["metrics"]["response_code"]["value"]==10409
    assert v["metrics"]["ace.1.humidity"]["quality"]=="ambiguous"
    assert v["metrics"]["ace.1.slot.0.material"]["value"]=="PLA"
    assert all(e["detail"]!="failed" for e in v["events"] if e["kind"]=="job.status")
    s.append(d["id"],packet("info",{"project":None}),time.time())
    s.append(d["id"],packet("multiColorBox",{"multi_color_box":[]},action="getInfo"),time.time())
    v=s.view(d,"receiving")["metrics"]
    assert v["job.filename"]["value"] is None and v["job.status"]["value"]=="no active job"
    assert v["ace.count"]["value"]==0 and "ace.1.temperature" not in v
    s.engine.dispose()

def test_retention_removes_samples_only_for_target(tmp_path):
    s=Store(tmp_path/"t.db")
    for identity in ("one","two"):
        d=registered(s,identity)
        s.append(d["id"],packet("tempature",{"curr_nozzle_temp":25}),time.time()-2*86400)
    s.prune(d["id"],1)
    with s.engine.connect() as c:
        for table in [reports,samples]:
            assert c.execute(select(func.count()).select_from(table)).scalar()==1
    s.engine.dispose()

@pytest.mark.asyncio
async def test_publish_surface():
    client=SimpleNamespace(publish=AsyncMock())
    await request_reports(client,20025,"test-device")
    calls=client.publish.await_args_list
    assert {json.loads(c.args[1])["type"] for c in calls} == {"info","tempature","fan","multiColorBox","print"}
    for c in calls:
        message=json.loads(c.args[1])
        assert message["action"]==("getInfo" if message["type"]=="multiColorBox" else "query")
        assert message["data"]=={}

@pytest.mark.asyncio
@pytest.mark.parametrize(("mode","digest","ctrl","expected"), [
    ("cloud","fixture",None,"Cloud mode"),("lan","changed",None,"different printer"),
    ("lan","fixture","http://10.0.0.3:18910/ctrl","unexpected session endpoint")])
async def test_refuse_unsafe_or_unavailable_sessions(monkeypatch,mode,digest,ctrl,expected):
    host="192.168.1.22"
    monkeypatch.setattr(adapters,"identify",AsyncMock(return_value=(
        DeviceInfo(host,"Kobra S1",mode,digest,1),
        {"ctrlType":"lan","token":"0"*32,"modelId":20025,"ctrlInfoUrl":ctrl,"cn":"fixture"})))
    post=AsyncMock()
    monkeypatch.setattr(adapters,"read_json",post)
    with pytest.raises(ConnectionIssue,match=expected):
        await anext(StockLAN().packets({"host":host,"identity":"fixture","poll":5}))
    post.assert_not_awaited()

def test_verified_network_source_and_uncertainty():
    host="192.168.1.22"
    mac="aa-bb-cc-dd-ee-ff"
    arp=f"  {host}     {mac}   dynamic\n"
    ident=mac_identity("uuid:fdm:AA-BB-CC-DD-EE-FF")
    assert ident==mac_identity(mac)
    ping=f"Reply from {host}: bytes=32 time<1ms TTL=64"
    assert measure(host,ident,ping,arp).values["network.rtt"]==(1,"ms","upper bound")
    assert measure(host,"wrong",ping,arp) is None
    no_echo=measure(host,ident,"Reply from 192.168.1.1: Destination host unreachable",arp)
    assert no_echo.values["network.echo_reply"][0] is False and "network.rtt" in no_echo.reset

def test_live_network_and_app_origin_while_mqtt_unavailable(tmp_path):
    s=Store(tmp_path/"t.db")
    d=registered(s)
    now=time.time()
    b=measure(d["host"],mac_identity("aa-bb-cc-dd-ee-ff"),"Reply from 192.168.1.22: bytes=32 time=3ms TTL=64",
              "  192.168.1.22   aa-bb-cc-dd-ee-ff   dynamic")
    s.append(d["id"],b,now,"windows-icmp")
    v=s.view(d,"unavailable")["metrics"]
    assert v["network.rtt"]["quality"]=="observed"
    assert v["network.rtt"]["source"]=="windows-icmp"
    assert s.history(d["id"],d["source"],0,["network.rtt"],5)[0]["source"]=="windows-icmp"
    window = s.aggregate(d["id"], d["source"], "network.rtt", now-60, 60)
    assert len(window) == 1 and window[0]["mean"] == 3 and window[0]["source"] == "windows-icmp"
    s.engine.dispose()

def test_demo_api_websocket_export_restart_and_origin(tmp_path):
    url="http://127.0.0.1"
    with TestClient(make_app(tmp_path),base_url=url) as c:
        credentials={"username":"test_owner","password":"integration-only-password"}
        assert c.get("/api/printers").status_code==401
        assert c.post("/api/account/create",json=credentials).status_code==200
        assert c.get("/api/printers").json()==[]
        assert c.post("/api/demo",headers={"Origin":"http://outside.invalid"}).status_code==403
        assert c.get("/api/health",headers={"Host":"unknown.invalid"}).status_code==403
        assert c.post("/api/probe",json={"host":"8.8.8.8"}).status_code==422
        assert c.post("/api/control",json={"action":"pause"}).status_code==404
        r=c.post("/api/demo",json={}).json()
        p=f"/api/printers/{r['id']}"
        assert r["source"]=="demo" and "identity" not in r
        with c.websocket_connect("ws://127.0.0.1/ws/"+r["id"]) as ws:
            assert "revision" in ws.receive_json()
        for _ in range(50):
            if c.get(p+"/overview").json()["metrics"].get("ace.count",{}).get("value")==1: break
            time.sleep(.03)
        assert c.get(p+"/overview").json()["metrics"]["ace.count"]["value"]==1
        history=c.get(p+"/export?format=json").json()
        assert history and all(s["source"]=="demo" for s in history)
        assert "quality" in c.get(p+"/export?format=csv").text
    with TestClient(make_app(tmp_path),base_url=url) as c:
        assert c.post("/api/account/login",json=credentials).status_code==200
        rows=c.get(p+"/export?format=json").json()
        assert any(s["id"]==history[0]["id"] and s["ts"]==history[0]["ts"] for s in rows)
