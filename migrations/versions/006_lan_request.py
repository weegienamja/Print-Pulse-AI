"""Remember explicit operator requests while waiting for printer discovery."""
from alembic import op

revision = "006"
down_revision = "005"


def upgrade():
    op.execute("ALTER TABLE devices ADD COLUMN lan_requested INTEGER NOT NULL DEFAULT 0")


def downgrade():
    op.execute("ALTER TABLE devices DROP COLUMN lan_requested")
