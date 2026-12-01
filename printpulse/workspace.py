import asyncio
import json
import time
from collections import deque
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request, Response
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from . import identity, retrieval, relay
from .retrieval import clean
from .identity import COOKIE, SESSION_DAYS, database

# Conservative USD per million tokens, peak prices on 2026-12-01 (input miss, hit, output).
PRICES = {"deepseek-flash": (.30,.006,1.20), "deepseek-v4-pro": (1.32,.044,3.96)}
PUBLIC_API = {"/api/health","/api/account/status","/api/account/create","/api/account/login"}
LOCAL_HOSTS = {"127.0.0.1","localhost"}

class Input(BaseModel):
    model_config=ConfigDict(extra="forbid")

class Login(Input):
    username: str = Field(min_length=1,max_length=64,pattern=r"^[a-zA-Z0-9_.@-]+$")
    password: SecretStr = Field(min_length=1,max_length=256)

class Key(Input):
    key: SecretStr = Field(min_length=8,max_length=500)

class Settings(Input):
    model: str = Field(max_length=120)
    enabled: bool
    daily: float = Field(ge=0,le=100,allow_inf_nan=False)
    monthly: float = Field(ge=0,le=500,allow_inf_nan=False)

class Entry(Input):
    text: str = Field(min_length=1,max_length=3200)
    @field_validator("text")
    @classmethod
    def trimmed(cls,value):
        if not value.strip():
            raise ValueError("Empty text")
        return value.strip()

class Question(Entry):
    device: str | None = Field(default=None,max_length=64)

def now_bounds():
    now = datetime.now(timezone.utc)
    start = now.replace(hour=0,minute=0,second=0,microsecond=0)
    return start.timestamp(), start.replace(day=1).timestamp()

def totals(db):
    day,month=now_bounds()
    return tuple(db.execute("SELECT COALESCE(SUM(estimate),0) FROM provider_calls WHERE created>=?",(t,)).fetchone()[0] for t in (day,month))

def settings(home):
    with database(home) as db:
        row=db.execute("SELECT * FROM provider_settings WHERE id=1").fetchone()
        day,month=totals(db)
        return dict(configured=bool(row["secret"]),models=json.loads(row["models"]),model=row["model"],enabled=bool(row["enabled"]),
                    daily=row["daily"],monthly=row["monthly"],today=day,this_month=month,
                    requests=db.execute("SELECT COUNT(*) FROM provider_calls").fetchone()[0])

def provider(key):
    return AsyncOpenAI(api_key=key,base_url="https://api.deepseek.com",timeout=24,max_retries=0)

def failure(exc):
    status=getattr(exc,"status_code",None)
    detail={401:"DeepSeek rejected the API key.",402:"The DeepSeek account has insufficient balance.",429:"DeepSeek is rate limited. Try again later."}
    return HTTPException(502,detail.get(status,"DeepSeek is unavailable. Your local workspace is still available."))

async def discover_models(key):
    try:
        async with provider(key) as client:
            response=await client.models.list()
            models=sorted({m.id for m in response.data if isinstance(m.id,str) and 0<len(m.id)<120})
    except Exception as exc:
        raise failure(exc) from None
    if not models:
        raise HTTPException(422,"DeepSeek returned no available models.")
    return models

def entries(home,limit=200,before=None):
    with database(home) as db:
        rows=db.execute("SELECT id,created,role,body,evidence IS NOT NULL AS has_evidence FROM workspace_entries WHERE id<? ORDER BY id DESC LIMIT ?",
                        (before or 2**63-1,limit)).fetchall()
        return [dict(r) for r in reversed(rows)]

def add_entry(db,role,text,device=None,evidence=None):
    db.execute("INSERT INTO workspace_entries(created,role,body,printer_id,evidence) VALUES(?,?,?,?,?)",
               (time.time(),role,text,device,json.dumps(evidence,ensure_ascii=False) if evidence else None))


MAX_OUTPUT = 900

def reserve(home, prompt, *, model=None, system=None, image_tokens=0, max_output=MAX_OUTPUT):
    with database(home) as db:
        db.execute("BEGIN IMMEDIATE")
        return reserve_in(db, prompt, model=model, system=system, image_tokens=image_tokens, max_output=max_output)

def reserve_in(db, prompt, *, model=None, system=None, image_tokens=0, max_output=MAX_OUTPUT):
    """Reserve within the caller's immediate transaction before spending."""
    cfg=db.execute("SELECT * FROM provider_settings WHERE id=1").fetchone()
    if not cfg["enabled"] or not cfg["secret"]:
        raise HTTPException(409,"Save a DeepSeek key and enable DeepSeek in Account first.")
    model = model or cfg["model"]
    if model not in PRICES or model not in json.loads(cfg["models"]):
        raise HTTPException(409,"Pricing must be verified for this model before sending paid requests.")
    rate,_,output=PRICES[model]
    text_system = retrieval.SYSTEM_PROMPT if system is None else system
    projection=((len(prompt.encode())+len(text_system.encode())+image_tokens+512)*rate+max_output*output)/1e6
    day,month=totals(db)
    if day+projection>cfg["daily"] or month+projection>cfg["monthly"]:
        raise HTTPException(409,"This request would exceed a configured AI spending limit.")
    rid=db.execute("INSERT INTO provider_calls(created,model,estimate,status) VALUES(?,?,?,'reserved')",
                   (time.time(),model,projection)).lastrowid
    return rid,model,identity.unprotect(cfg["secret"]).decode()

def settle(db,rid,model,usage):
    if usage:
        inp,out=usage.prompt_tokens,usage.completion_tokens
        hit=min(inp,getattr(usage,"prompt_cache_hit_tokens",0) or 0)
        miss_rate,hit_rate,out_rate=PRICES[model]
        estimate=((inp-hit)*miss_rate+hit*hit_rate+out*out_rate)/1e6
        db.execute("UPDATE provider_calls SET status='complete',estimate=?,input_tokens=?,output_tokens=?,cached_tokens=? WHERE id=?",
                   (estimate,inp,out,hit,rid))
    else:
        db.execute("UPDATE provider_calls SET status='usage unavailable' WHERE id=?",(rid,))


def routes(home, mobile_host):
    router=APIRouter()
    attempts=deque(maxlen=40)
    auth_lock=asyncio.Lock()
    key_lock=asyncio.Lock()
    ask_lock=asyncio.Lock()
    index_lock=asyncio.Lock()

    @router.get("/api/account/status")
    def account(request:Request):
        owner=identity.username(home)
        signed=identity.signed_in(home,request.cookies.get(COOKIE))
        local=not relay.hosted() and request.scope["scheme"]=="http" and request.url.hostname in LOCAL_HOSTS
        return {"ready":owner is not None,"signed_in":signed,"username":owner if signed else None,
                "hosted":relay.hosted(),"workspace_url":request.app.state.cloud["url"] if local else None,
                "workspace_ready":request.app.state.cloud["ready"] if local else False,"can_create":local and owner is None,"mobile_host":mobile_host if signed else None}

    async def authenticate(body,req,response,create):
        if create and (relay.hosted() or req.scope["scheme"]!="http" or req.url.hostname not in LOCAL_HOSTS):
            raise HTTPException(403,"Create the workspace account on the PC.")
        pwd=body.password.get_secret_value()
        if create and len(pwd)<12:
            raise HTTPException(422,"Choose a passphrase of at least 12 characters.")
        async with auth_lock:
            now=time.monotonic()
            while attempts and attempts[0]<now-60:
                attempts.popleft()
            if len(attempts)>=12:
                raise HTTPException(429,"Too many attempts. Try again in one minute.")
            try:
                token=await asyncio.to_thread(identity.sign_in,home,body.username,pwd,create)
            except HTTPException:
                attempts.append(now)
                raise
        response.set_cookie(COOKIE,token,httponly=True,samesite="strict",secure=req.scope["scheme"]=="https",
                            max_age=86400*SESSION_DAYS,path="/")
        return {"ok":True}

    @router.post("/api/account/create")
    async def create(body:Login,request:Request,response:Response):
        return await authenticate(body,request,response,True)

    @router.post("/api/account/login")
    async def login(body:Login,request:Request,response:Response):
        return await authenticate(body,request,response,False)

    @router.post("/api/account/logout")
    def logout(request:Request,response:Response):
        with database(home) as db:
            db.execute("DELETE FROM sessions WHERE digest=?",(identity.digest(request.cookies.get(COOKIE,"")),))
        response.delete_cookie(COOKIE,path="/",httponly=True,samesite="strict",secure=request.scope["scheme"]=="https")
        return {"ok":True}

    @router.get("/api/workspace")
    def workspace():
        return {"entries":entries(home),"ai":settings(home)}

    @router.post("/api/workspace/notes")
    def note(body:Question,request:Request):
        if body.device and body.device not in request.app.state.monitor.devices:
            raise HTTPException(404,"Unknown printer")
        with database(home) as db:
            add_entry(db,"note",clean(body.text),body.device)
        return {"ok":True}

    @router.get("/api/workspace/journal")
    def older(before:int=Query(ge=1)):
        return entries(home,200,before)

    @router.post("/api/ai/key")
    async def save_key(body:Key):
        key=body.key.get_secret_value().strip()
        async with key_lock:
            models=await discover_models(key)
            secret=identity.protect(key.encode())
            with database(home) as db:
                old=db.execute("SELECT model FROM provider_settings WHERE id=1").fetchone()[0]
                model=old if old in models else next((m for m in models if m in PRICES),models[0])
                db.execute("UPDATE provider_settings SET secret=?,models=?,model=? WHERE id=1",(secret,json.dumps(models),model))
        return settings(home)

    @router.post("/api/ai/test")
    async def test_key():
        async with key_lock:
            with database(home) as db:
                blob=db.execute("SELECT secret FROM provider_settings WHERE id=1").fetchone()[0]
            if not blob:
                raise HTTPException(409,"Save a key first.")
            models=await discover_models(identity.unprotect(blob).decode())
            with database(home) as db:
                db.execute("UPDATE provider_settings SET models=?, enabled=CASE WHEN model IN (SELECT value FROM json_each(?)) THEN enabled ELSE 0 END",
                           (json.dumps(models),json.dumps(models)))
        return settings(home)

    @router.post("/api/ai/remove")
    async def remove():
        async with key_lock:
            with database(home) as db:
                db.execute("UPDATE provider_settings SET secret=NULL,models='[]',model='',enabled=0")
        return settings(home)

    @router.post("/api/ai/settings")
    async def configure(body:Settings):
        async with key_lock:
            with database(home) as db:
                row=db.execute("SELECT models,secret FROM provider_settings").fetchone()
                if body.model and body.model not in json.loads(row["models"]):
                    raise HTTPException(422,"Choose a model from the authenticated model list.")
                if body.enabled and (not row["secret"] or body.model not in PRICES):
                    raise HTTPException(422,"Validated credentials and a model with verified pricing are required.")
                db.execute("UPDATE provider_settings SET model=?,enabled=?,daily=?,monthly=?",
                           (body.model,int(body.enabled),body.daily,body.monthly))
        return settings(home)

    @router.get("/api/workspace/evidence/{entry_id}")
    def evidence(entry_id:int):
        with database(home) as db:
            row=db.execute("SELECT evidence FROM workspace_entries WHERE id=? AND role='answer'",(entry_id,)).fetchone()
        if row is None:
            raise HTTPException(404,"Answer not found.")
        return json.loads(row["evidence"] or "[]")

    @router.get("/api/knowledge")
    def knowledge():
        with database(home) as db:
            sources=[dict(r) for r in db.execute("SELECT title,url FROM guide_chunks ORDER BY title")]
        return dict(**retrieval.index_status(home),prompt=retrieval.SYSTEM_PROMPT,sources=sources)

    @router.post("/api/knowledge/install")
    async def install_encoder():
        async with index_lock:
            try:
                await asyncio.to_thread(retrieval.embeddings.install,home)
                await asyncio.to_thread(retrieval.prepare,home)
            except (OSError,ValueError):
                raise HTTPException(503,"Could not install the verified search model. Keyword retrieval is available.")
        return await asyncio.to_thread(knowledge)

    @router.post("/api/assistant")
    async def ask(body:Question,request:Request):
        if ask_lock.locked():
            raise HTTPException(409,"An answer is already in progress. Try again when it finishes.")
        async with ask_lock:
            mon=request.app.state.monitor
            if body.device and body.device not in mon.devices:
                raise HTTPException(404,"Unknown printer")
            cfg=settings(home)
            if not cfg["configured"] or not cfg["enabled"]:
                raise HTTPException(409,"Save a DeepSeek key and enable DeepSeek in Account first.")
            packet=await asyncio.to_thread(retrieval.packet,home,mon,body.device,body.text)
            prompt=json.dumps(packet,ensure_ascii=False,separators=(",",":"))
            rid,model,key=reserve(home,prompt)
            try:
                async with provider(key) as client:
                    result=await client.chat.completions.create(model=model,max_tokens=MAX_OUTPUT,
                        extra_body={"thinking":{"type":"disabled"}}, messages=[
                        {"role":"system","content":retrieval.SYSTEM_PROMPT},
                        {"role":"user","content":prompt}])
                answer=result.choices[0].message.content
                if not isinstance(answer,str) or not answer.strip():
                    raise ValueError("Empty answer")
            except Exception as exc:
                with database(home) as db:
                    definitive=getattr(exc,"status_code",None) in (400,401,402,403,429)
                    db.execute("UPDATE provider_calls SET status='failed',estimate=CASE WHEN ? THEN 0 ELSE estimate END WHERE id=?",
                               (int(definitive),rid))
                raise failure(exc) from None
            with database(home) as db:
                settle(db,rid,model,result.usage)
                add_entry(db,"question",clean(body.text),body.device)
                add_entry(db,"answer",clean(answer),body.device,packet["evidence"])
            return {"ok":True}
    return router
