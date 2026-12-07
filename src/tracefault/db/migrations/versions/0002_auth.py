"""Add explicit tenant and project scope, no automatic grants."""
from alembic import op
from tracefault.db.schema_v0002 import AUTH_TABLES

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    for table in AUTH_TABLES:
        table.create(bind=op.get_bind(), checkfirst=False)


def downgrade():
    for table in reversed(AUTH_TABLES):
        table.drop(bind=op.get_bind(), checkfirst=False)
