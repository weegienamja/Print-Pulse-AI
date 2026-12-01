"""Immutable schema used by the first Alembic revision."""
from sqlalchemy import (JSON, Column, Float, ForeignKey, Index, Integer,
                        MetaData, String, Table, UniqueConstraint)

metadata = MetaData()
devices = Table("devices", metadata,
    Column("id", String, primary_key=True), Column("identity", String, unique=True, nullable=False),
    Column("name", String, nullable=False), Column("source", String, nullable=False),
    Column("host", String), Column("poll", Integer, nullable=False),
    Column("retention", Integer, nullable=False), Column("created", Float, nullable=False))
reports = Table("reports", metadata,
    Column("id", Integer, primary_key=True), Column("device", ForeignKey("devices.id"), nullable=False),
    Column("ts", Float, nullable=False), Column("kind", String, nullable=False),
    Column("raw", JSON, nullable=False))
Index("ix_reports_device_ts", reports.c.device, reports.c.ts)
samples = Table("samples", metadata,
    Column("id", Integer, primary_key=True), Column("device", ForeignKey("devices.id"), nullable=False),
    Column("report_id", ForeignKey("reports.id", ondelete="CASCADE"), nullable=False),
    Column("ts", Float, nullable=False), Column("metric", String, nullable=False),
    Column("value", JSON), Column("unit", String, nullable=False), Column("quality", String, nullable=False))
Index("ix_samples_series", samples.c.device, samples.c.metric, samples.c.ts)
Index("ix_samples_report", samples.c.report_id)
latest = Table("latest", metadata,
    Column("device", ForeignKey("devices.id"), primary_key=True), Column("metric", String, primary_key=True),
    Column("ts", Float, nullable=False), Column("value", JSON), Column("unit", String, nullable=False),
    Column("quality", String, nullable=False))
events = Table("events", metadata,
    Column("id", Integer, primary_key=True), Column("device", ForeignKey("devices.id"), nullable=False),
    Column("ts", Float, nullable=False), Column("kind", String, nullable=False), Column("detail", String, nullable=False))
Index("ix_events_device_ts", events.c.device, events.c.ts)
