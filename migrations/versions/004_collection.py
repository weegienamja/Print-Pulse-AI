"""Wait for LAN mode on physical devices without a verified printer report."""
from alembic import op

revision = "004"
down_revision = "003"


def upgrade():
    op.execute("ALTER TABLE devices ADD COLUMN lan_ready INTEGER NOT NULL DEFAULT 0")
    op.execute("""UPDATE devices SET lan_ready=1 WHERE source='anycubic-lan' AND EXISTS (
        SELECT 1 FROM reports WHERE reports.device=devices.id
        AND COALESCE(reports.origin, devices.source)='anycubic-lan'
        AND reports.kind NOT IN ('network.echo','app.printer_info'))""")


def downgrade():
    op.execute("ALTER TABLE devices DROP COLUMN lan_ready")
