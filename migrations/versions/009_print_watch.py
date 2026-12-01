"""Persist monitoring schedules, confirmation state and incident evidence."""

from alembic import op

revision = "009"
down_revision = "008"


def upgrade():
    op.execute("""CREATE TABLE watch_rules (
        device TEXT PRIMARY KEY REFERENCES devices(id), enabled INTEGER NOT NULL DEFAULT 0,
        minutes INTEGER NOT NULL DEFAULT 5, job TEXT NOT NULL DEFAULT '', due REAL NOT NULL DEFAULT 0,
        candidate TEXT NOT NULL DEFAULT '', candidate_at REAL NOT NULL DEFAULT 0,
        checked REAL NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '')""")
    op.execute("""CREATE TABLE watch_alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, device TEXT NOT NULL REFERENCES devices(id), job TEXT NOT NULL,
        category TEXT NOT NULL, created REAL NOT NULL, observation TEXT NOT NULL, diagnosis TEXT NOT NULL DEFAULT '',
        evidence TEXT NOT NULL, acknowledged INTEGER NOT NULL DEFAULT 0, UNIQUE(device,job,category))""")


def downgrade():
    op.execute("DROP TABLE watch_alerts")
    op.execute("DROP TABLE watch_rules")
