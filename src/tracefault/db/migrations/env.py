from alembic import context
from tracefault.db.models import metadata

connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("Use tracefault.db.migrate.migrate with an explicit PostgreSQL URL")
context.configure(connection=connection, target_metadata=metadata, compare_type=True,
                  transactional_ddl=True)
with context.begin_transaction():
    context.run_migrations()
