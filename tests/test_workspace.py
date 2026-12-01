import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from printpulse import identity, workspace
from printpulse.web import make_app

LOGIN={"username":"tester","password":"fixture-passphrase-only"}
HOST="192.168.1.22"
PC="http://127.0.0.1"
PHONE="https://"+HOST+":8787"
FIRST="sk-test-fake-first"
SECOND="sk-test-fake-second"

@pytest.fixture
def provider(monkeypatch):
    state={"reject":False, "error":False}
    class Double:
        def __init__(self,key):
            self.models=SimpleNamespace(list=self.models_list)
            self.chat=SimpleNamespace(completions=SimpleNamespace(create=self.chat_create))
            self.key=key
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def models_list(self):
            if state["reject"]:raise ValueError(self.key)
            return SimpleNamespace(data=[SimpleNamespace(id="deepseek-flash")])
        async def chat_create(self,**args):
            if state["error"]:raise ValueError(self.key)
            state["last"]=args
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Fixture answer"))],
                   usage=SimpleNamespace(prompt_tokens=100,completion_tokens=4,prompt_cache_hit_tokens=10))
    monkeypatch.setattr(workspace,"provider",Double)
    return state

def create(c):
    result=c.post("/api/account/create",json=LOGIN)
    assert result.status_code==200, result.text


def test_paired_phone_strict_tls_across_restarts(tmp_path):
    import socket
    import ssl
    from printpulse.mobile_tls import credentials
    def handshake(server, sock):
        with server.wrap_socket(sock, server_side=True) as connection:
            connection.sendall(b"paired")

    pinned = None
    for _ in range(2):
        config = credentials(tmp_path, HOST)
        if pinned is None:
            pinned = ssl.create_default_context(cafile=str(tmp_path/"mobile-tls"/"authority.pem"))
            pinned.verify_flags |= ssl.VERIFY_X509_STRICT
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(config["ssl_certfile"], config["ssl_keyfile"], config["ssl_keyfile_password"])
        left, right = socket.socketpair()
        with left, right, ThreadPoolExecutor(max_workers=1) as pool:
            left.settimeout(3)
            right.settimeout(3)
            connected = pool.submit(handshake, server, left)
            with pinned.wrap_socket(right, server_hostname=HOST) as phone:
                assert phone.recv(6) == b"paired"
            connected.result(timeout=3)

def test_owner_pairing_device_isolation_and_persistence(tmp_path):
    app=make_app(tmp_path,mobile_host=HOST)
    with TestClient(app,base_url=PC) as pc, TestClient(app,base_url=PHONE) as phone:
        assert phone.post("/api/account/create",json=LOGIN).status_code==403
        assert phone.get("/api/android/download").status_code==401
        create(pc)
        assert pc.post("/api/account/create",json=LOGIN).status_code==409
        assert phone.post("/api/account/login",json=LOGIN|{"password":"wrong"}).status_code==401
        assert phone.post("/api/account/login",json=LOGIN).status_code==200
        assert "secure" in phone.post("/api/account/login",json=LOGIN).headers["set-cookie"].lower()
        assert pc.cookies.get(identity.COOKIE)!=phone.cookies.get(identity.COOKIE)
        assert pc.post("/api/workspace/notes",json={"text":"written on PC"}).status_code==200
        assert phone.get("/api/workspace").json()["entries"][0]["body"]=="written on PC"
        assert phone.post("/api/workspace/notes",json={"text":"written on phone"}).status_code==200
        assert pc.get("/api/workspace").json()["entries"][-1]["body"]=="written on phone"
        assert phone.post("/api/workspace/notes",headers={"Origin":"https://elsewhere.invalid"},json={"text":"no"}).status_code==403
        assert phone.post("/api/account/logout",json={}).status_code==200
        assert phone.get("/api/workspace").status_code==401
        assert pc.get("/api/workspace").status_code==200
        saved=pc.cookies.get(identity.COOKIE)
    with TestClient(make_app(tmp_path),base_url=PC) as c:
        c.cookies.set(identity.COOKIE,saved)
        assert len(c.get("/api/workspace").json()["entries"])==2

def test_validated_key_replacement_restart_deletion_and_safe_errors(tmp_path,provider):
    with TestClient(make_app(tmp_path),base_url=PC) as c:
        create(c)
        assert c.post("/api/ai/key",json={"key":FIRST}).json()["configured"] is True
        provider["reject"]=True
        failed=c.post("/api/ai/key",json={"key":SECOND})
        assert failed.status_code==502 and SECOND not in failed.text
        with identity.database(tmp_path) as db:
            blob=db.execute("SELECT secret FROM provider_settings").fetchone()[0]
        assert FIRST.encode() not in blob and identity.unprotect(blob).decode()==FIRST
        provider["reject"]=False
        assert c.post("/api/ai/key",json={"key":SECOND}).json()["models"]==["deepseek-flash"]
        assert FIRST not in c.get("/api/workspace").text and SECOND not in c.get("/api/workspace").text
        assert "bad" not in c.post("/api/ai/key",json={"key":"bad"}).text
    with TestClient(make_app(tmp_path),base_url=PC) as c:
        c.post("/api/account/login",json=LOGIN)
        assert c.post("/api/ai/test",json={}).json()["configured"]
        assert not c.post("/api/ai/remove",json={}).json()["configured"]
        assert c.post("/api/ai/test",json={}).status_code==409
        with identity.database(tmp_path) as db:
            assert db.execute("SELECT secret FROM provider_settings").fetchone()[0] is None

def test_shared_chat_redaction_failures_and_spending_limit(tmp_path,provider):
    cfg={"model":"deepseek-flash","enabled":True,"daily":0.1,"monthly":0.1}
    with TestClient(make_app(tmp_path),base_url=PC) as c:
        create(c)
        assert c.post("/api/assistant",json={"text":"why?"}).status_code==409
        c.post("/api/ai/key",json={"key":FIRST})
        c.post("/api/ai/settings",json=cfg)
        c.post("/api/workspace/notes",json={"text":"printer at 192.168.0.1"})
        assert c.post("/api/assistant",json={"text":"help"}).status_code==200
        assert "192.168.0.1" not in json.dumps(provider["last"])
        assert provider["last"]["messages"][0]["content"] == workspace.retrieval.SYSTEM_PROMPT
        assert provider["last"]["max_tokens"] == workspace.MAX_OUTPUT
        data=c.get("/api/workspace").json()
        assert data["entries"][-1]["body"]=="Fixture answer" and data["ai"]["requests"]==1
        provider["error"]=True
        resp=c.post("/api/assistant",json={"text":"unavailable?"})
        assert resp.status_code==502 and FIRST not in resp.text
        assert c.post("/api/workspace/notes",json={"text":"still working"}).status_code==200
        c.post("/api/ai/settings",json=cfg|{"monthly":0})
        assert c.post("/api/assistant",json={"text":"no budget"}).status_code==409

def test_concurrent_budget_reservations(tmp_path,provider):
    with TestClient(make_app(tmp_path),base_url=PC) as c:
        create(c);c.post("/api/ai/key",json={"key":FIRST})
        c.post("/api/ai/settings",json={"model":"deepseek-flash","enabled":True,"daily":0.0035,"monthly":1.0})
        def claim(_):
            try:
                workspace.reserve(tmp_path,"test")
                return True
            except HTTPException as e:
                assert e.status_code==409
                return False
        with ThreadPoolExecutor(2) as pool:
            assert sum(pool.map(claim,range(2)))==1
