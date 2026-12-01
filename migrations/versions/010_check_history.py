"""Link each camera check to its own Flash request and retained frame."""

from alembic import op

revision = "010"
down_revision = "009"


def upgrade():
    op.execute("""CREATE TABLE camera_checks (
        call_id INTEGER PRIMARY KEY REFERENCES provider_calls(id),
        device TEXT NOT NULL REFERENCES devices(id), job TEXT NOT NULL, captured REAL NOT NULL,
        follow_up INTEGER NOT NULL, price_factor REAL NOT NULL,
        category TEXT, observation TEXT)""")
    op.execute(
        "CREATE INDEX camera_checks_by_device ON camera_checks(device, call_id DESC)"
    )
    op.execute("""CREATE TABLE camera_frames (
        call_id INTEGER PRIMARY KEY REFERENCES camera_checks(call_id),
        captured REAL NOT NULL, bytes INTEGER NOT NULL, jpeg BLOB NOT NULL)""")


def downgrade():
    op.execute("DROP TABLE camera_frames")
    op.execute("DROP TABLE camera_checks")
