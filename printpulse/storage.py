import os
import time
import uuid
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Column, Float, Integer, MetaData, String, cast, create_engine, delete, event, func, insert, select, text
from sqlalchemy.dialects.sqlite import insert as upsert
from sqlalchemy.engine import URL

from .schema_v1 import metadata as initial_schema
from .normalize import BASE_UNITS

schema = MetaData()
for table in initial_schema.sorted_tables:
    current = table.to_metadata(schema)
    if table.name == "devices":
        current.append_column(Column("lan_ready", Integer, nullable=False, server_default="0"))
        current.append_column(Column("lan_requested", Integer, nullable=False, server_default="0"))
    if table.name in ("latest", "reports", "samples"):
        current.append_column(Column("origin", String))
devices, events, latest, reports, samples = (schema.tables[k] for k in ("devices", "events", "latest", "reports", "samples"))


def data_root():
    return Path(os.environ.get("PRINTPULSE_HOME") or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PrintPulseAI")


def next_id(table):
    return text("(SELECT last_id+1 FROM collector_ids WHERE kind='" + table.name + "')")

class Store:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(URL.create("sqlite", database=str(path)), connect_args={"timeout": 10})

        @event.listens_for(self.engine, "connect")
        def pragmas(db, _):
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=10000")
        with self.engine.connect() as c:
            c.exec_driver_sql("PRAGMA journal_mode=WAL")
        cfg = Config()
        cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations").replace("%", "%%"))
        cfg.attributes["engine"] = self.engine
        command.upgrade(cfg, "head")

    def register(self, identity, name, source, host, poll, retention, lan_ready=None):
        with self.engine.begin() as c:
            record = dict(id=str(uuid.uuid4()), identity=identity, name=name, source=source, host=host,
                          poll=poll, retention=retention, created=time.time())
            changed = {k: record[k] for k in ("host", "poll", "retention")}
            if lan_ready is not None:
                changed["lan_ready"] = record["lan_ready"] = int(lan_ready)
                changed["lan_requested"] = record["lan_requested"] = 0
            stmt = upsert(devices).values(**record)
            c.execute(stmt.on_conflict_do_update(index_elements=["identity"],
                      set_=changed))
            return dict(c.execute(select(devices).where(devices.c.identity == identity)).mappings().one())

    def request_lan(self, did):
        with self.engine.begin() as c:
            c.execute(devices.update().where(devices.c.id == did, devices.c.source == "anycubic-lan",
                      devices.c.lan_ready == 0).values(lan_requested=1))
            return dict(c.execute(select(devices).where(devices.c.id == did)).mappings().one())

    def devices(self):
        with self.engine.connect() as c:
            return [dict(x) for x in c.execute(select(devices).order_by(devices.c.created)).mappings()]

    def log(self, device, kind, detail):
        with self.engine.begin() as c:
            c.execute(insert(events).values(id=next_id(events), device=device, ts=time.time(), kind=kind, detail=detail))

    def append(self, device, batch, ts, origin=None):
        with self.engine.begin() as c:
            rid = c.execute(insert(reports).values(id=next_id(reports), device=device, ts=ts, kind=batch.kind, raw=batch.raw, origin=origin).returning(reports.c.id)).scalar_one()
            selected = ("job.status", "job.task", "state", "response_code")
            old = dict(c.execute(select(latest.c.metric, latest.c.value).where(
                latest.c.device == device, latest.c.metric.in_(selected))).all())
            clear = set(batch.reset)
            if "job.task" in batch.values and old.get("job.task") != batch.values["job.task"][0]:
                clear.add("job.")
            for prefix in clear:
                c.execute(delete(latest).where(latest.c.device == device, latest.c.metric.startswith(prefix)))
            rows = [dict(metric=k, value=v, device=device, ts=ts, unit=u, quality=q, origin=origin)
                    for k, (v, u, q) in batch.values.items()]
            if rows:
                c.execute(insert(samples), [dict(row, report_id=rid) for row in rows])
                stmt = upsert(latest)
                c.execute(stmt.on_conflict_do_update(index_elements=["device", "metric"],
                          set_={k: getattr(stmt.excluded, k) for k in ("ts", "value", "quality", "unit", "origin")}), rows)
            for k in selected:
                if k in batch.values and old.get(k) != batch.values[k][0]:
                    c.execute(insert(events).values(id=next_id(events), device=device, ts=ts, kind=k,
                              detail=str(batch.values[k][0])))

    def view(self, device, connection):
        did, source = device["id"], device["source"]
        with self.engine.connect() as c:
            rows = c.execute(select(latest).where(latest.c.device == did).order_by(latest.c.metric)).mappings()
            values = {r["metric"]: dict(r, source=r["origin"] or source) for r in rows}
            for k, unit in BASE_UNITS.items():
                values.setdefault(k, dict(device=did, metric=k, value=None, unit=unit, ts=None, source=source, quality="unknown"))
            for row in values.values():
                is_network = row["source"] == "windows-icmp"
                if row["ts"] and row["quality"] in ("observed", "upper bound", "ambiguous") and (
                        (not is_network and connection != "receiving") or time.time() - row["ts"] > max(45, 3 * device["poll"])):
                    row["quality"] = "stale"
            def recent(table):
                query = select(table).where(table.c.device == did).order_by(table.c.id.desc()).limit(35)
                return [dict(row, source=row.get("origin") or source) for row in c.execute(query).mappings()]
            return dict(metrics=values, events=recent(events), reports=recent(reports))

    def history(self, did, source, since, metrics, limit):
        q = select(samples).where(samples.c.device == did, samples.c.ts >= since)
        if metrics:
            q = q.where(samples.c.metric.in_(metrics))
        with self.engine.connect() as c:
            rows = c.execute(q.order_by(samples.c.ts.desc(), samples.c.id.desc()).limit(limit)).mappings()
            return [dict(row, source=row["origin"] or source) for row in rows][::-1]

    def aggregate(self, did, source, metric, since, seconds):
        bucket = (cast(samples.c.ts / seconds, Integer) * seconds).label("ts")
        number = cast(samples.c.value, Float)
        origin = func.coalesce(samples.c.origin, source).label("source")
        q = select(bucket, origin, samples.c.unit, func.count().label("count"),
                   func.min(number).label("minimum"), func.avg(number).label("mean"),
                   func.max(number).label("maximum")).where(
            samples.c.device == did, samples.c.metric == metric, samples.c.ts >= since,
            samples.c.quality == "observed", func.json_type(samples.c.value).in_(["integer", "real"])
        ).group_by(bucket, origin, samples.c.unit).order_by(bucket)
        with self.engine.connect() as c:
            return [dict(row, device=did, metric=metric, quality="aggregated", bucket_seconds=seconds)
                    for row in c.execute(q).mappings()]

    def prune(self, device, days):
        cutoff = time.time() - days * 86400
        with self.engine.begin() as c:
            for table in (reports, events, latest):
                c.execute(delete(table).where(table.c.device == device, table.c.ts < cutoff))
