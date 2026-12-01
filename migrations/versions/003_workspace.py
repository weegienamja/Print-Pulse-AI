"""Single-owner workspace and shared AI history."""
from alembic import op
revision = "003"
down_revision = "002"

def upgrade():
    for sql in (
        "CREATE TABLE owner (id INTEGER PRIMARY KEY CHECK(id=1), username TEXT NOT NULL, salt BLOB NOT NULL, verifier BLOB NOT NULL)",
        "CREATE TABLE sessions (digest TEXT PRIMARY KEY, expires REAL NOT NULL)",
        "CREATE INDEX ix_session_expiry ON sessions(expires)",
        "CREATE TABLE workspace_entries (id INTEGER PRIMARY KEY, created REAL NOT NULL, role TEXT NOT NULL, body TEXT NOT NULL)",
        "CREATE TABLE provider_settings (id INTEGER PRIMARY KEY CHECK(id=1), secret BLOB, models TEXT NOT NULL DEFAULT '[]', model TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 0, daily REAL NOT NULL DEFAULT 0.25, monthly REAL NOT NULL DEFAULT 3)",
        "INSERT INTO provider_settings(id) VALUES(1)",
        "CREATE TABLE provider_calls (id INTEGER PRIMARY KEY, created REAL NOT NULL, model TEXT NOT NULL, estimate REAL NOT NULL, status TEXT NOT NULL, input_tokens INTEGER, output_tokens INTEGER, cached_tokens INTEGER)",
    ):
        op.execute(sql)

def downgrade():
    for name in ("provider_calls", "provider_settings", "workspace_entries", "sessions", "owner"):
        op.execute("DROP TABLE " + name)
