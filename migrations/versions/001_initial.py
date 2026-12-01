"""Local printers, reports, typed readings and lifecycle evidence."""
from alembic import op
from printpulse.schema_v1 import metadata

revision = "001"
down_revision = None

def upgrade():
    metadata.create_all(op.get_bind())

def downgrade():
    metadata.drop_all(op.get_bind())
