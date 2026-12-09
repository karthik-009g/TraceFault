"""Add OTel identities and artifact links; protect registered trace rows."""
from alembic import op
from tracefault.db.schema_v0008 import trace_identity,trace_evidence_links
revision="0008"
down_revision="0007"
branch_labels=None
depends_on=None

def upgrade():
    trace_identity.create(bind=op.get_bind(),checkfirst=False)
    trace_evidence_links.create(bind=op.get_bind(),checkfirst=False)
    op.execute("""
CREATE FUNCTION tf_trace_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'registered trace is immutable' USING ERRCODE='23514';
END $$;
""")
    op.execute("""
CREATE FUNCTION tf_trace_base_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF EXISTS (SELECT 1 FROM trace_identity WHERE span_id=OLD.id) THEN
   RAISE EXCEPTION 'registered trace is immutable' USING ERRCODE='23514';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;
""")
    op.execute("""
CREATE FUNCTION tf_trace_identity_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE state text; parent_id uuid; parent_trace text; parent_correlation uuid;
BEGIN
 SELECT r.status,s.parent_span_id INTO state,parent_id
 FROM trace_spans s JOIN case_executions c ON c.id=s.case_execution_id AND c.project_id=s.project_id
 JOIN runs r ON r.id=c.run_id AND r.project_id=c.project_id
 WHERE s.id=NEW.span_id AND s.project_id=NEW.project_id AND s.case_execution_id=NEW.case_execution_id
 FOR UPDATE OF r;
 IF state IS DISTINCT FROM 'PERSISTING' THEN
   RAISE EXCEPTION 'trace registration requires persistence stage' USING ERRCODE='23514';
 END IF;
 IF parent_id IS NOT NULL THEN
   SELECT otel_trace_id,correlation_id INTO parent_trace,parent_correlation FROM trace_identity WHERE span_id=parent_id;
   IF parent_trace IS DISTINCT FROM NEW.otel_trace_id OR parent_correlation IS DISTINCT FROM NEW.correlation_id THEN
     RAISE EXCEPTION 'trace parent lineage mismatch' USING ERRCODE='23514';
   END IF;
 END IF;
 RETURN NEW;
END $$;
""")
    op.execute("CREATE TRIGGER tf_trace_identity_insert BEFORE INSERT ON trace_identity FOR EACH ROW EXECUTE FUNCTION tf_trace_identity_guard()")
    for table in ("trace_identity","trace_evidence_links"):
        op.execute(f"CREATE TRIGGER tf_{table}_immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION tf_trace_immutable()")
    op.execute("CREATE TRIGGER tf_trace_base_immutable BEFORE UPDATE OR DELETE ON trace_spans FOR EACH ROW EXECUTE FUNCTION tf_trace_base_guard()")
def downgrade():
    op.execute("DROP TRIGGER tf_trace_base_immutable ON trace_spans")
    op.execute("DROP TRIGGER tf_trace_identity_insert ON trace_identity")
    for table in ("trace_evidence_links","trace_identity"):
        op.execute(f"DROP TRIGGER tf_{table}_immutable ON {table}")
    for fn in ("tf_trace_immutable","tf_trace_base_guard","tf_trace_identity_guard"):
        op.execute(f"DROP FUNCTION {fn}()")
    trace_evidence_links.drop(bind=op.get_bind(),checkfirst=False)
    trace_identity.drop(bind=op.get_bind(),checkfirst=False)
