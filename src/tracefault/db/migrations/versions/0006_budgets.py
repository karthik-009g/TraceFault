"""Persist provider budgets and in-flight reservations."""
from alembic import op
from tracefault.db.schema_v0006 import provider_budgets,usage_reservations
revision="0006"
down_revision="0005"
branch_labels=None
depends_on=None
def upgrade():
    provider_budgets.create(bind=op.get_bind(),checkfirst=False)
    usage_reservations.create(bind=op.get_bind(),checkfirst=False)
def downgrade():
    usage_reservations.drop(bind=op.get_bind(),checkfirst=False)
    provider_budgets.drop(bind=op.get_bind(),checkfirst=False)
