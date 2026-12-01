import json
import time

from fastapi.testclient import TestClient

from printpulse import capacity, retrieval
from printpulse.identity import database
from printpulse.normalize import Batch
from printpulse.storage import Store
from printpulse.web import make_app
from test_workspace import PC, create, provider, FIRST


def test_capacity_paired_refresh_cache_thresholds_and_loss(tmp_path, monkeypatch):
    now=int(time.time())
    calls=[]
    def read(home):
        calls.append(home)
        return now, 10*capacity.GIB, 8*capacity.GIB, capacity.GIB, 8*1024**2
    monkeypatch.setattr(capacity,"paired",lambda home:True)
    monkeypatch.setattr(capacity,"read_meter",read)
    with TestClient(make_app(tmp_path),base_url=PC) as c:
        assert c.get("/api/storage").status_code==401
        create(c)
        result=c.post("/api/storage/refresh",json={}).json()
        assert result["server"]["low"] and result["server"]["percent"]==89
        assert result["server"]["reserve"]==8*1024**2
        assert result["local"]["database"]>0
        settings={"enabled":True,"warn_percent":95,"min_gib":0.5}
        assert not c.post("/api/storage/preferences",json=settings).json()["server"]["low"]
        assert len(calls)==1
        assert c.post("/api/storage/preferences",json=settings|{"warn_percent":103}).status_code==422
    def unavailable(_):
        raise OSError()
    monkeypatch.setattr(capacity,"read_meter",unavailable)
    with TestClient(make_app(tmp_path),base_url=PC) as c:
        from test_workspace import LOGIN
        c.post("/api/account/login",json=LOGIN)
        status=c.post("/api/storage/refresh",json={}).json()
        assert status["failed"] and status["server"]["checked"]==now
        off=c.post("/api/storage/preferences",json=settings|{"enabled":False}).json()
        assert not off["preferences"]["enabled"]
        with database(tmp_path) as db:
            db.execute("UPDATE capacity_history SET checked=?", (now-3600,))
        assert c.get("/api/storage").json()["server"]["stale"]


def test_retrieval_scopes_and_history(tmp_path,provider):
    store=Store(tmp_path/"telemetry.sqlite3")
    a=store.register("a","Printer A","anycubic-lan","192.168.0.20",10,30)
    b=store.register("b","Printer B","anycubic-lan","192.168.0.21",10,30)
    now=time.time()
    for device,val,stamp in ((a,195,now-900),(a,205,now-200),(a,300,now-90000),(b,288,now-500)):
        batch=Batch("temperature",{})
        batch.put("nozzle",val,"°C")
        store.append(device["id"],batch,stamp,"anycubic-lan")
    store.engine.dispose()
    with TestClient(make_app(tmp_path),base_url=PC) as c:
        create(c)
        for d,detail in ((a,"Jam on the left spool"),(b,"Jam marker privatematerial")):
            assert c.post("/api/workspace/notes",json={"device":d["id"],"text":detail}).is_success
        assert c.post("/api/workspace/notes",json={"device":"missing","text":"note"}).status_code==404
        assert c.get("/api/knowledge").json()["notes"]==2
        c.post("/api/ai/key",json={"key":FIRST})
        c.post("/api/ai/settings",json={"model":"deepseek-flash","enabled":True,"daily":.1,"monthly":1})
        assert c.post("/api/assistant",json={"device":a["id"],"text":"Is this jam 11518 linked to slower nozzle heating in the last 2 hours?"}).is_success
        context=json.loads(provider["last"]["messages"][1]["content"])
        assert "privatematerial" not in json.dumps(context)
        history=next(r for r in context["evidence"] if r["title"]=="nozzle history")
        assert history["data"]["samples"]==2 and history["data"]["mean"]==200
        assert any(r["title"]=="nozzle by time" for r in context["evidence"])
        assert any("11518" in r["title"] for r in context["evidence"])
        assert not any("10107" in r["title"] for r in context["evidence"])
        assert any(r["title"]=="Operator note" for r in context["evidence"])
        entry=c.get("/api/workspace").json()["entries"][-1]
        assert entry["has_evidence"]
        assert c.get("/api/workspace/evidence/"+str(entry["id"])).json()==context["evidence"]
        assert c.post("/api/assistant",json={"text":"Do I have measurements for my server space?"}).is_success
        no_server=json.loads(provider["last"]["messages"][1]["content"])
        assert not any(r["id"]=="S1" for r in no_server["evidence"])
