import secrets
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient
from printpulse import identity, relay
from printpulse.normalize import Batch
from printpulse.storage import Store
from printpulse.web import make_app


def test_cloud_receives_once_and_two_sessions_share_a_journal(tmp_path, monkeypatch):
    local, remote = tmp_path/"pc", tmp_path/"cloud"
    store = Store(local/"telemetry.sqlite3")
    device = store.register("fixture", "Demo unit", "demo", None, 10, 1)["id"]
    owner = {"username":"demo", "password":secrets.token_urlsafe(20)}
    identity.sign_in(local,owner["username"],owner["password"],True)
    batch = Batch("fixture", {}, {"nozzle":(40,"°C","observed")})
    store.append(device,batch,time.time()-2*86400)
    packet = relay.take_page(local,[0,0],SimpleNamespace(states={device:"receiving"}),True)
    cred = tmp_path/"credentials"
    cred.mkdir()
    token = secrets.token_urlsafe(48)
    (cred/"collector").write_text(token)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY",str(cred))
    monkeypatch.setenv("PRINTPULSE_PUBLIC_HOST","workspace.example")
    base = "https://workspace.example"
    with TestClient(make_app(remote),base_url=base) as pc:
        assert pc.get("/api/printers").status_code == 401
        assert pc.get("/relay/cursor").status_code == 401
        assert pc.post("/api/account/create",json=owner).status_code == 403
        headers = {"Authorization":"Bearer "+token}
        result = pc.post("/relay/batch",headers=headers,json=packet)
        assert result.status_code == 200 and result.json()["need_owner"] is False
        assert pc.post("/relay/batch",headers=headers,json=packet).status_code == 409
        assert pc.post("/api/account/login",json=owner).is_success
        assert pc.get("/api/printers").json()[0]["id"] == device
        assert pc.post("/api/workspace/notes",json={"text":"Shared fixture observation"}).is_success
        first_cookie=pc.cookies.get(identity.COOKIE)
        pc.cookies.clear()
        assert pc.post("/api/account/login",json=owner).is_success
        assert pc.cookies.get(identity.COOKIE) != first_cookie
        assert pc.get("/api/workspace").json()["entries"][0]["body"] == "Shared fixture observation"
        with pc.websocket_connect("wss://workspace.example/ws/"+device) as ws:
            assert "revision" in ws.receive_json()
        store.prune(device,1)
        store.append(device,batch,time.time())
        second = relay.take_page(local,result.json()["cursor"],SimpleNamespace(states={}),False)
        assert len(second["reports"]) == 1
        assert pc.post("/relay/batch",headers=headers,json=second).is_success
    store.engine.dispose()
