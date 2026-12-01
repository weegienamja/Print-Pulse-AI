"""Record provenance for each measured, simulated or manually supplied observation."""
from alembic import op
import sqlalchemy as sa

revision = "002"
down_revision = "001"

def upgrade():
    for table in ("samples", "latest", "reports"):
        op.add_column(table, sa.Column("origin", sa.String(), nullable=True))
def downgrade():
    for table in ("samples", "latest", "reports"):
        op.drop_column(table, "origin")
