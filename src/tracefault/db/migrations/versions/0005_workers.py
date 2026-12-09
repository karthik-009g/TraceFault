"""Add durable jobs and global provider capacity pools."""
from alembic import op
from tracefault.db.schema_v0005 import provider_pools, run_jobs

revision="0005"
down_revision="0004"
branch_labels=None
depends_on=None

def upgrade():
    provider_pools.create(bind=op.get_bind(),checkfirst=False)
    run_jobs.create(bind=op.get_bind(),checkfirst=False)
    op.create_index("ix_run_jobs_due","run_jobs",["status","available_at"])
    op.create_index("ix_run_jobs_pool_lease","run_jobs",["pool","status","lease_until"])

def downgrade():
    run_jobs.drop(bind=op.get_bind(),checkfirst=False)
    provider_pools.drop(bind=op.get_bind(),checkfirst=False)
