"""One Windows collector sends bounded, idempotent telemetry pages to one HTTPS workspace."""
import asyncio
import hmac
import json
import logging
import os
import shutil
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from fastapi import APIRouter, HTTPException, Request
from . import identity
from .identity import database

COLUMNS = {
    "devices": "id identity name source host poll retention created lan_ready lan_requested",
    "reports": "id device ts kind raw origin",
    "samples": "device report_id ts metric value unit quality origin",
    "latest": "device ts metric value unit quality origin",
    "events": "id device ts kind detail",
}
COLUMNS = {name: fields.split() for name, fields in COLUMNS.items()}
PAGE = 32


def hosted():
    return bool(os.environ.get("PRINTPULSE_PUBLIC_HOST"))


def secret_file(name):
    directory = Path(os.environ["CREDENTIALS_DIRECTORY"])
    return (directory / name).read_bytes().strip()


def configure(home, url, token):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("","/"):
        raise ValueError("Enter the HTTPS origin of the workspace.")
    if len(token) < 40:
        raise ValueError("A collector credential of at least 40 characters is required.")
    from .mobile_tls import atomic
    atomic(home/"collector.dpapi", identity.protect(json.dumps({"url":url.rstrip("/"),"token":token}).encode()))


def pairing(home):
    path = home/"collector.dpapi"
    return json.loads(identity.unprotect(path.read_bytes())) if path.is_file() else None


def cursor(db):
    row = db.execute("SELECT report_id,event_id FROM relay_cursor WHERE id=1").fetchone()
    return list(row)


def take_page(home, start, monitor, need_owner):
    def rows(db, table, suffix="", args=()):
        return [list(r) for r in db.execute("SELECT "+",".join(COLUMNS[table])+" FROM "+table+" "+suffix,args)]
    with database(home) as db:
        db.execute("BEGIN")
        devices = rows(db,"devices")
        reports = rows(db,"reports","WHERE id>? ORDER BY id LIMIT ?",(start[0],PAGE))
        events = rows(db,"events","WHERE id>? ORDER BY id LIMIT ?",(start[1],128))
        high = reports[-1][0] if reports else start[0]
        samples = rows(db,"samples","WHERE report_id>? AND report_id<=? ORDER BY report_id,id",(start[0], high))
        current = len(reports) < PAGE
        latest = rows(db,"latest") if current else []
        owner = None
        if need_owner:
            record = db.execute("SELECT username,hex(salt),hex(verifier) FROM owner").fetchone()
            owner = list(record) if record else None
    return dict(start=start,devices=devices,reports=reports,events=events,samples=samples,latest=latest,
                current=current,states=dict(monitor.states),owner=owner)


def accept_page(home, packet):
    if shutil.disk_usage(home).free < 192 * 1024**2:
        raise HTTPException(507,"Hosted storage needs more space.")
    if not isinstance(packet,dict) or not isinstance(packet.get("states"),dict):
        raise HTTPException(422,"Invalid collector packet.")
    for table, limit in (("devices",128),("reports",PAGE),("events",128),("samples",8192),("latest",8192)):
        batch=packet.get(table)
        if not isinstance(batch,list) or len(batch)>limit or any(not isinstance(row,list) or len(row)!=len(COLUMNS[table]) for row in batch):
            raise HTTPException(422,"Invalid collector rows.")
    with database(home) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        start=cursor(db)
        if packet.get("start")!=start:
            raise HTTPException(409,"Refresh the collector cursor.")
        ends=[]
        for i,table in enumerate(("reports","events")):
            ids=[r[0] for r in packet[table]]
            if any(type(n) is not int or n<=start[i] for n in ids) or sorted(set(ids))!=ids:
                raise HTTPException(422,"Invalid collector sequence.")
            ends.append(ids[-1] if ids else start[i])
        if any(not start[0]<r[1]<=ends[0] for r in packet["samples"]):
            raise HTTPException(422,"Sample outside report window.")
        for table in ("devices","reports","events","samples","latest"):
            fields=COLUMNS[table]
            sql="INSERT INTO "+table+"("+",".join(fields)+") VALUES("+",".join("?" for _ in fields)+")"
            if table=="devices":
                sql+=" ON CONFLICT(id) DO UPDATE SET "+",".join(k+"=excluded."+k for k in fields[1:])
            if table=="latest":
                if not packet["current"]:
                    continue
                for d in packet["devices"]:
                    db.execute("DELETE FROM latest WHERE device=?",(d[0],))
            db.executemany(sql,packet[table])
        owner=packet.get("owner")
        if owner and db.execute("SELECT 1 FROM owner").fetchone() is None:
            name,salt,verifier=owner
            salt,verifier=bytes.fromhex(salt),bytes.fromhex(verifier)
            if len(salt)!=16 or len(verifier)!=64 or not 1<=len(name)<=64:
                raise HTTPException(422,"Invalid workspace owner.")
            db.execute("INSERT INTO owner(id,username,salt,verifier) VALUES(1,?,?,?)",(name,salt,verifier))
        db.execute("UPDATE relay_cursor SET report_id=?,event_id=?,seen=?,states=? WHERE id=1",
                   (*ends,time.time(),json.dumps(packet["states"])))
        return dict(cursor=ends,need_owner=db.execute("SELECT 1 FROM owner").fetchone() is None)


def reload_monitor(monitor):
    with database(monitor.home) as db:
        record=db.execute("SELECT seen,states FROM relay_cursor WHERE id=1").fetchone()
    monitor.devices={d["id"]:d for d in monitor.store.devices()}
    monitor.states=json.loads(record["states"]) if time.time()-record["seen"]<65 else {
        did:"Collector offline · showing last readings" for did in monitor.devices}
    for did in monitor.devices:
        monitor.versions[did]=monitor.versions.get(did,0)+1


def routes(home):
    router=APIRouter()
    async def authenticated(request):
        actual=request.headers.get("authorization","")
        if not hmac.compare_digest(actual.encode(), b"Bearer "+secret_file("collector")):
            raise HTTPException(401,"Collector authentication required.")

    @router.get("/relay/cursor")
    async def status(request:Request):
        await authenticated(request)
        with database(home) as db:
            return dict(cursor=cursor(db),need_owner=db.execute("SELECT 1 FROM owner").fetchone() is None)

    @router.post("/relay/batch")
    async def ingest(request:Request):
        await authenticated(request)
        size=request.headers.get("content-length","0")
        if not size.isdecimal() or len(size)>10 or int(size)>2_000_000:
            raise HTTPException(413,"Batch too large.")
        data=bytearray()
        async for chunk in request.stream():
            if len(data)+len(chunk)>2_000_000:
                raise HTTPException(413,"Batch too large.")
            data.extend(chunk)
        try:
            answer=await asyncio.to_thread(accept_page,home,json.loads(data))
        except (ValueError, TypeError, KeyError, sqlite3.IntegrityError, OverflowError) as exc:
            raise HTTPException(422,"Invalid collector packet.") from exc
        reload_monitor(request.app.state.monitor)
        return answer
    return router


async def hosted_watch(monitor):
    next_prune=0
    while True:
        reload_monitor(monitor)
        if time.time()>=next_prune:
            for did,d in tuple(monitor.devices.items()):
                await asyncio.to_thread(monitor.store.prune,did,d["retention"])
            next_prune=time.time()+3600
        await asyncio.sleep(20)


async def send_loop(home, monitor, config, state):
    timeout=aiohttp.ClientTimeout(total=18)
    headers={"Authorization":"Bearer "+config["token"]}
    async with aiohttp.ClientSession(headers=headers,timeout=timeout,trust_env=False) as client:
        position=None
        retry=2
        while True:
            try:
                if position is None:
                    async with client.get(config["url"]+"/relay/cursor",allow_redirects=False) as res:
                        res.raise_for_status()
                        position=await res.json()
                packet=await asyncio.to_thread(take_page,home,position["cursor"],monitor,position["need_owner"])
                async with client.post(config["url"]+"/relay/batch",json=packet,allow_redirects=False) as res:
                    res.raise_for_status()
                    position=await res.json()
                state["ready"]=not position["need_owner"]
                retry=2
                await asyncio.sleep(8 if packet["current"] and len(packet["events"])<128 else .1)
            except (aiohttp.ClientError,TimeoutError,OSError,ValueError) as exc:
                logging.getLogger("printpulse.relay").warning("Collector delivery delayed (%s). Local recording continues.",type(exc).__name__)
                position=None
                await asyncio.sleep(retry)
                retry=min(60,retry*2)

if __name__ == "__main__":
    import argparse
    from getpass import getpass
    from .storage import data_root
    parser = argparse.ArgumentParser(description="Pair this Windows collector with its hosted workspace.")
    parser.add_argument("url", help="HTTPS workspace origin")
    args = parser.parse_args()
    home = data_root()
    home.mkdir(parents=True, exist_ok=True)
    configure(home, args.url, getpass("Collector credential: "))
    print("Collector paired. Restart PrintPulse to begin forwarding.")
