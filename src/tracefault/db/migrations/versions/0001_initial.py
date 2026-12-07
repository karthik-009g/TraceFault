"""Initial 32-entity metadata schema plus assessment evidence links."""
from alembic import op
from tracefault.db.schema_v0001 import metadata

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    metadata.create_all(bind=op.get_bind(), checkfirst=False)


def downgrade():
    metadata.drop_all(bind=op.get_bind(), checkfirst=False)
