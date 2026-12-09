"""Immutable artifact index and protection of attached evidence metadata."""
from alembic import op
from tracefault.db.schema_v0007 import artifact_index
revision="0007"
down_revision="0006"
branch_labels=None
depends_on=None
def upgrade():
    artifact_index.create(bind=op.get_bind(),checkfirst=False)
    op.execute("""
CREATE FUNCTION tf_artifact_index_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE expected text; run_state text;
BEGIN
 IF TG_OP <> 'INSERT' THEN
   RAISE EXCEPTION 'artifact index immutable' USING ERRCODE='23514';
 END IF;
 SELECT r.status INTO run_state FROM runs r JOIN case_executions c ON r.id=c.run_id
 WHERE c.id=NEW.case_execution_id AND c.project_id=NEW.project_id FOR UPDATE OF r;
 IF run_state IS DISTINCT FROM 'PERSISTING' THEN
   RAISE EXCEPTION 'artifact attachment requires persistence stage' USING ERRCODE='23514';
 END IF;
 SELECT content_sha256 INTO expected FROM evidence_objects
 WHERE id=NEW.evidence_id AND project_id=NEW.project_id AND case_execution_id=NEW.case_execution_id FOR UPDATE;
 IF expected IS DISTINCT FROM NEW.content_sha256 THEN
   RAISE EXCEPTION 'artifact digest differs from evidence' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
""")
    op.execute("""
CREATE FUNCTION tf_attached_evidence_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF EXISTS (SELECT 1 FROM artifact_index WHERE evidence_id=OLD.id) THEN
   RAISE EXCEPTION 'attached evidence immutable' USING ERRCODE='23514';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;
""")
    op.execute("CREATE TRIGGER tf_artifact_guard BEFORE INSERT OR UPDATE OR DELETE ON artifact_index FOR EACH ROW EXECUTE FUNCTION tf_artifact_index_guard()")
    op.execute("CREATE TRIGGER tf_attached_guard BEFORE UPDATE OR DELETE ON evidence_objects FOR EACH ROW EXECUTE FUNCTION tf_attached_evidence_guard()")
def downgrade():
    op.execute("DROP TRIGGER tf_attached_guard ON evidence_objects")
    op.execute("DROP TRIGGER tf_artifact_guard ON artifact_index")
    op.execute("DROP FUNCTION tf_attached_evidence_guard()")
    op.execute("DROP FUNCTION tf_artifact_index_guard()")
    artifact_index.drop(bind=op.get_bind(),checkfirst=False)
