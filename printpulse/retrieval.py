"""Local reference retrieval and bounded, printer-scoped evidence packets."""
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from . import capacity, embeddings
from .identity import database

LIBRARY = Path(__file__).parent / "knowledge"
SYSTEM_PROMPT = (LIBRARY / "diagnostic-prompt.md").read_text(encoding="utf-8").strip()
STOP = set("what when where this that these those could would should have does about there from with some been is are the and for how can you my why help show print printer do did does it on to an at by of as be in or if up were was me its much has i we am after before".split())


def clean(text):
    text = re.sub(r"(?i)\b(?:sk-[\w-]{8,}|bearer\s+\S+|(?:token|password|api[_-]?key)\s*[:=]\s*\S+)", "[redacted]", text)
    text = re.sub(r"(?i)(?:https?|rtsp|ftp)://\S+|[A-Z]:\\[^\n,;]+", "[private location]", text)
    text = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b|(?i:\b(?:[a-f\d]{2}[:-]){5}[a-f\d]{2}\b|\b(?:[a-f\d]{4}-){3}[a-f\d]{4}\b)", "[device]", text)
    return text[:4000]


def prepare(home):
    guides = json.loads((LIBRARY / "guides.json").read_text(encoding="utf-8"))
    engine = embeddings.encoder(home)
    with database(home) as db:
        active = {g["slug"] for g in guides}
        for row in db.execute("SELECT slug FROM guide_chunks").fetchall():
            if row["slug"] not in active:
                db.execute("DELETE FROM guide_chunks WHERE slug=?", (row["slug"],))
        for guide in guides:
            db.execute("""INSERT INTO guide_chunks(slug,title,url,body) VALUES(:slug,:title,:url,:body)
                ON CONFLICT(slug) DO UPDATE SET title=excluded.title,url=excluded.url,body=excluded.body,
                embedding=NULL,model=NULL WHERE title<>excluded.title OR url<>excluded.url OR body<>excluded.body""",guide)
        pending = db.execute("SELECT id,title,body FROM guide_chunks WHERE embedding IS NULL OR model<>?", (embeddings.MODEL,)).fetchall()
        if engine and pending:
            vectors = embeddings.embed(engine, [r["title"]+". "+r["body"] for r in pending])
            db.executemany("UPDATE guide_chunks SET embedding=?,model=? WHERE id=?",
                           [(v.tobytes(), embeddings.MODEL, r["id"]) for r,v in zip(pending,vectors)])
        db.execute("INSERT INTO guide_search(guide_search) VALUES('rebuild')")


def index_status(home):
    with database(home) as db:
        guides, vectors = db.execute("SELECT COUNT(*),COUNT(embedding) FROM guide_chunks").fetchone()
        notes = db.execute("SELECT COUNT(*) FROM workspace_entries WHERE role='note'").fetchone()[0]
    return dict(guides=guides, vectors=vectors, notes=notes, semantic=bool(vectors and embeddings.encoder(home)))


def keywords(question):
    words = dict.fromkeys(w for w in re.findall(r"[a-z0-9]{2,}",question.lower()) if w not in STOP)
    return " OR ".join('"'+w+'"' for w in list(words)[:14])


def references(db, home, question, query):
    ranks = {}
    if query:
        matches = db.execute("SELECT rowid FROM guide_search WHERE guide_search MATCH ? ORDER BY rank LIMIT 4",(query,)).fetchall()
        ranks.update({r[0]: 1/(4+i) for i,r in enumerate(matches)})
    rows = db.execute("SELECT * FROM guide_chunks ORDER BY id").fetchall()
    engine = embeddings.encoder(home)
    if engine and rows:
        vector = embeddings.embed(engine,[question])[0]
        scores = sorted(((float(vector @ np.frombuffer(r["embedding"], dtype="<f4")),r["id"]) for r in rows
                         if r["embedding"] and r["model"] == embeddings.MODEL), reverse=True)
        for i,(score,idx) in enumerate(scores[:4]):
            if score >= .30:
                ranks[idx] = ranks.get(idx,0) + 1/(4+i)
    codes = set(re.findall(r"\b\d{5}\b",question))
    if codes:
        for r in rows:
            known = set(re.findall(r"\b\d{5}\b",r["title"]))
            if known and known.isdisjoint(codes):
                ranks.pop(r["id"],None)
            elif known & codes:
                ranks[r["id"]] = 2
    by_id = {r["id"]:r for r in rows}
    return [by_id[idx] for idx in sorted(ranks,key=ranks.get,reverse=True)[:3]]


def window_seconds(question):
    text = question.lower()
    match = re.search(r"\b(\d{1,4}|seven|one|two|three)\s*(minutes?|hours?|days?|weeks?)\b",text)
    if match:
        word,unit = match.groups()
        value = int(word) if word.isdigit() else {"seven":7,"one":1,"two":2,"three":3}[word]
        step = {"minute":60,"hour":3600,"day":86400,"week":604800}[unit.rstrip("s")]
        return max(60,min(30*86400,value*step))
    return (7 if "week" in text else 30 if "month" in text else 1)*86400


def utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="seconds")


def packet(home, monitor, did, question):
    now = time.time()
    since = now - window_seconds(question)
    device = monitor.devices.get(did)
    evidence = []
    def add(tag,title,data,link=None):
        item = dict(id=tag,title=title,data=data)
        if link:
            item["url"] = link
        evidence.append(item)

    if device:
        state = monitor.states.get(did,"unknown")
        view = monitor.store.view(device,state)
        metrics = view["metrics"]
        keys = [k for k in ("state","firmware","app.firmware","nozzle","nozzle_target","bed","bed_target","chamber",
                            "job.status","job.progress","job.current_layer","response_code","network.rtt") if k in metrics]
        keys += [k for k in sorted(metrics) if k.startswith("ace.") and not k.endswith(".id")][:10]
        for key in keys:
            m = metrics[key]
            if m["ts"] and m["value"] is not None:
                add("M"+str(len(evidence)+1),key,dict(value=clean(str(m["value"]))[:100],unit=m["unit"],quality=m["quality"],
                                                       source=m["source"],observed=utc(m["ts"])))

    query = keywords(question)
    with database(home) as db:
        if device:
            rows = db.execute("""SELECT metric,unit,COALESCE(origin,?) source, count(*) n,
                min(ts) first,max(ts) last,min(CAST(value AS REAL)) low,avg(CAST(value AS REAL)) mean,max(CAST(value AS REAL)) high
                FROM samples WHERE device=? AND ts BETWEEN ? AND ? AND quality='observed'
                AND (metric IN ('bed','nozzle','chamber','network.rtt','bed_target','nozzle_target','job.progress')
                OR metric LIKE 'ace.%.humidity' OR metric LIKE 'ace.%.temp')
                AND json_type(value) IN ('integer','real') GROUP BY metric,unit,source ORDER BY metric,source LIMIT 16""",
                (device["source"],did,since,now)).fetchall()
            for i,r in enumerate(rows,1):
                add("H"+str(i),r["metric"]+" history",dict(unit=r["unit"],source=r["source"],samples=r["n"],
                    first=utc(r["first"]),last=utc(r["last"]),minimum=r["low"],mean=round(r["mean"],3),maximum=r["high"]))
            if re.search(r"error|fault|failed|incident|code|failures",question,re.I):
                errors = db.execute("""SELECT value,COALESCE(origin,?) source,count(*) n,min(ts) first,max(ts) last
                    FROM samples WHERE device=? AND metric='response_code' AND ts BETWEEN ? AND ?
                    GROUP BY value,source ORDER BY n DESC LIMIT 6""",(device["source"],did,since,now))
                for i,r in enumerate(errors,1):
                    add("F"+str(i),"Error-code reports",dict(code=clean(str(r["value"]))[:40],source=r["source"],
                        reports=r["n"],first=utc(r["first"]),last=utc(r["last"])))
            if re.search(r"trend|warm.?up|heating|cooling|slower|over time",question,re.I):
                width=max(60,int((now-since)/8))
                buckets=db.execute("""SELECT metric,unit,COALESCE(origin,?) source, CAST((ts-?)/? AS INTEGER) bucket,
                    count(*) n,min(ts) first,max(ts) last,avg(CAST(value AS REAL)) mean
                    FROM samples WHERE device=? AND metric IN ('nozzle','bed','nozzle_target','bed_target')
                    AND ts BETWEEN ? AND ? AND quality='observed' AND json_type(value) IN ('integer','real')
                    GROUP BY metric,unit,source,bucket ORDER BY metric,source,bucket""",
                    (device["source"],since,width,did,since,now))
                series={}
                for r in buckets:
                    key=(r["metric"],r["unit"],r["source"])
                    series.setdefault(key,[]).append(dict(first=utc(r["first"]),last=utc(r["last"]),samples=r["n"],mean=round(r["mean"],2)))
                for i,((metric,unit,source),buckets) in enumerate(series.items(),1):
                    add("T"+str(i),metric+" by time",dict(unit=unit,source=source,bucket_seconds=width,intervals=buckets))
            for r in db.execute("""SELECT id,kind,detail,ts FROM events WHERE device=? AND ts BETWEEN ? AND ?
                     ORDER BY ts DESC,id DESC LIMIT 10""",(did,since,now)):
                add("E"+str(r["id"]),r["kind"],dict(detail=clean(r["detail"])[:160],at=utc(r["ts"]),source=device["source"] if r["kind"]!="connection" else "collector"))
        if query:
            notes = db.execute("""SELECT e.* FROM journal_search j JOIN workspace_entries e ON e.id=j.rowid
                    WHERE journal_search MATCH ? AND e.role='note' AND (e.printer_id=? OR e.printer_id IS NULL)
                    ORDER BY rank LIMIT 4""",(query,did)).fetchall()
            for r in notes:
                add("N"+str(r["id"]),"Operator note",dict(text=clean(r["body"])[:550],at=utc(r["created"]),
                                                          scope="selected printer" if r["printer_id"] else "workspace"))
        for r in references(db,home,question,query):
            add("D"+str(r["id"]),r["title"],dict(summary=r["body"],kind="reference summary"),r["url"])
        recent = [dict(role=r["role"],text=clean(r["body"])[:450],scope="selected printer" if r["printer_id"] else "workspace")
                  for r in reversed(db.execute("""SELECT role,body,printer_id FROM workspace_entries
                      WHERE printer_id IS ? OR (role='note' AND printer_id IS NULL) ORDER BY id DESC LIMIT 6""",(did,)).fetchall())]
    if re.search(r"\b(storage|disk|server|space|hetzner|reserve|capacity)\b", question,re.I):
        add("L1","Active workspace",dict(**capacity.local_usage(home),unit="bytes",observed=utc(now),role="active workspace database"))
        s = capacity.summary(home)
        pref = capacity.preferences(home)
        if s and pref["enabled"]:
            add("S1","Hetzner workspace filesystem" if capacity.hosted() else "Hetzner staging filesystem",dict(**{k:v for k,v in s.items() if k!="checked"},
                observed=utc(s["checked"]),unit="bytes",warning_percent=pref["warn_percent"],minimum_free_GiB=pref["min_gib"]))
    return dict(question=clean(question),as_of=utc(now),window_start=utc(since),
                printer=clean(device["name"]) if device else None,connection=monitor.states.get(did),
                evidence=evidence,conversation=recent)
