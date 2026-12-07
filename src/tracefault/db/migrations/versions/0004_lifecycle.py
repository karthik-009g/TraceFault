"""Protect managed run transitions and persistence."""
from alembic import op
from tracefault.db.schema_v0004 import run_requests

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

FUNCTIONS = [
'''
CREATE FUNCTION tf_run_transition_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE expected integer; recorded integer; assessed integer;
BEGIN
 SELECT expected_cases INTO expected FROM run_requests WHERE run_id=OLD.id;
 IF NOT FOUND THEN
   IF TG_OP='DELETE' THEN RETURN OLD; END IF;
   RETURN NEW;
 END IF;
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'managed run cannot be deleted' USING ERRCODE='23514'; END IF;
 IF (to_jsonb(NEW)-'status'-'revision') IS DISTINCT FROM (to_jsonb(OLD)-'status'-'revision') THEN
   RAISE EXCEPTION 'managed run identity immutable' USING ERRCODE='23514';
 END IF;
 IF NEW.revision<>OLD.revision+1 OR NOT (
    (OLD.status='CREATED' AND NEW.status='VALIDATING') OR
    (OLD.status='VALIDATING' AND NEW.status='QUEUED') OR
    (OLD.status='QUEUED' AND NEW.status='PREPARING_ENV') OR
    (OLD.status='PREPARING_ENV' AND NEW.status='RUNNING') OR
    (OLD.status='RUNNING' AND NEW.status='ASSESSING') OR
    (OLD.status='ASSESSING' AND NEW.status='PERSISTING') OR
    (OLD.status='PERSISTING' AND NEW.status IN ('COMPLETED','PARTIAL')) OR
    (OLD.status NOT IN ('COMPLETED','PARTIAL','FAILED_INFRA','CANCELLED') AND NEW.status IN ('FAILED_INFRA','CANCELLED'))
 ) THEN RAISE EXCEPTION 'invalid managed run transition' USING ERRCODE='23514'; END IF;
 IF NEW.status IN ('COMPLETED','PARTIAL','FAILED_INFRA') THEN
   SELECT count(*), count(*) FILTER (WHERE execution_status='COMPLETED' AND evaluation_status='ASSESSED')
   INTO recorded,assessed FROM case_executions WHERE run_id=OLD.id;
   IF (NEW.status='COMPLETED' AND (recorded<>expected OR assessed<>expected))
      OR (NEW.status='PARTIAL' AND (assessed=0 OR assessed>=expected))
      OR (NEW.status='FAILED_INFRA' AND assessed<>0)
   THEN RAISE EXCEPTION 'terminal status disagrees with case coverage' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
''',
'''
CREATE FUNCTION tf_run_case_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE target_run uuid; state text; plan jsonb; expected_definition jsonb;
BEGIN
 IF TG_OP='INSERT' THEN target_run:=NEW.run_id; ELSE target_run:=OLD.run_id; END IF;
 SELECT r.status,r.manifest INTO state,plan FROM runs r JOIN run_requests q ON q.run_id=r.id
 WHERE r.id=target_run FOR UPDATE OF r;
 IF NOT FOUND THEN
   IF TG_OP='UPDATE' AND EXISTS (SELECT 1 FROM run_requests WHERE run_id=NEW.run_id) THEN
     RAISE EXCEPTION 'cannot move case into managed run' USING ERRCODE='23514';
   END IF;
   IF TG_OP='DELETE' THEN RETURN OLD; END IF;
   RETURN NEW;
 END IF;
 IF TG_OP<>'INSERT' OR state<>'PERSISTING' THEN
   RAISE EXCEPTION 'managed results are append-only during persistence' USING ERRCODE='23514';
 END IF;
 SELECT c.definition INTO expected_definition FROM dataset_cases c WHERE c.id=NEW.case_id AND c.split=plan->'dataset'->>'split';
 IF NOT FOUND OR NEW.record->>'run_id' IS DISTINCT FROM NEW.run_id::text
 OR NEW.record->>'case_id' IS DISTINCT FROM expected_definition->>'case_key'
 OR NEW.record->>'execution_mode' IS DISTINCT FROM plan->>'execution_mode'
 OR NEW.record->>'execution_status' IS DISTINCT FROM NEW.execution_status
 OR NEW.record->>'evaluation_status' IS DISTINCT FROM NEW.evaluation_status
 OR NEW.record->>'oracle_verdict' IS DISTINCT FROM NEW.oracle_verdict
 OR NEW.record->'expected_semantics' IS DISTINCT FROM expected_definition->'expected_semantics'
 THEN RAISE EXCEPTION 'case outside managed run plan or inconsistent record' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
''',
'''
CREATE FUNCTION tf_request_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'run request is immutable' USING ERRCODE='23514';
END $$;
'''
]
TRIGGERS=(
 ("tf_run_transition","runs","UPDATE OR DELETE","tf_run_transition_guard"),
 ("tf_run_case","case_executions","INSERT OR UPDATE OR DELETE","tf_run_case_guard"),
 ("tf_run_request","run_requests","UPDATE OR DELETE","tf_request_guard"),
)
def upgrade():
    run_requests.create(bind=op.get_bind(),checkfirst=False)
    for sql in FUNCTIONS: op.execute(sql)
    for name,table,events,fn in TRIGGERS:
        op.execute(f"CREATE TRIGGER {name} BEFORE {events} ON {table} FOR EACH ROW EXECUTE FUNCTION {fn}()")

def downgrade():
    for name,table,events,fn in reversed(TRIGGERS):
        op.execute(f"DROP TRIGGER {name} ON {table}")
        op.execute(f"DROP FUNCTION {fn}()")
    run_requests.drop(bind=op.get_bind(),checkfirst=False)
