"""Move forward only after an entire collector page has committed."""
from alembic import op

revision="007"
down_revision="006"

def upgrade():
    op.execute("CREATE TABLE relay_cursor (id INTEGER PRIMARY KEY CHECK(id=1),report_id INTEGER NOT NULL,event_id INTEGER NOT NULL,seen REAL NOT NULL,states TEXT NOT NULL)")
    op.execute("INSERT INTO relay_cursor SELECT 1,COALESCE((SELECT MAX(id) FROM reports),0),COALESCE((SELECT MAX(id) FROM events),0),0,'{}'")

    # Preserve collector sequences even when retention removes every old report.
    op.execute("CREATE TABLE collector_ids (kind TEXT PRIMARY KEY, last_id INTEGER NOT NULL)")
    for kind in ("reports","events"):
        op.execute(f"INSERT INTO collector_ids SELECT '{kind}',COALESCE(MAX(id),0) FROM {kind}")
        op.execute(f"CREATE TRIGGER track_{kind} AFTER INSERT ON {kind} BEGIN UPDATE collector_ids SET last_id=MAX(last_id,NEW.id) WHERE kind='{kind}'; END")

def downgrade():
    for kind in ("reports","events"):
        op.execute(f"DROP TRIGGER track_{kind}")
    op.execute("DROP TABLE collector_ids")
    op.execute("DROP TABLE relay_cursor")
