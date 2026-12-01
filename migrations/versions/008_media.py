"""Track sliced file transfers independently of telemetry retention."""
from alembic import op
revision = "008"
down_revision = "007"


def upgrade():
    op.execute("""CREATE TABLE transfers (
        id TEXT PRIMARY KEY, device TEXT NOT NULL REFERENCES devices(id), name TEXT NOT NULL,
        size INTEGER NOT NULL, received INTEGER NOT NULL DEFAULT 0,
        state TEXT NOT NULL, updated REAL NOT NULL)""")


def downgrade():
    op.execute("DROP TABLE transfers")
