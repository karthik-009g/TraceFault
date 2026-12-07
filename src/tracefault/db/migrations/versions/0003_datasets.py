"""Seal registered dataset versions; historical unregistered fixtures remain unchanged."""
from alembic import op
from tracefault.db.schema_v0003 import dataset_seals

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

FUNCTIONS = """
CREATE FUNCTION tf_guard_dataset_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF EXISTS (SELECT 1 FROM dataset_seals WHERE version_id=OLD.id) THEN
   RAISE EXCEPTION 'sealed dataset version is immutable' USING ERRCODE='23514';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;
CREATE FUNCTION tf_guard_dataset_case() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE old_version uuid; new_version uuid;
BEGIN
 IF TG_OP <> 'INSERT' THEN old_version := OLD.dataset_version_id; END IF;
 IF TG_OP <> 'DELETE' THEN new_version := NEW.dataset_version_id; END IF;
 -- Serialize case changes against publication, including attempts to move cases.
 PERFORM id FROM dataset_versions WHERE id IN (old_version,new_version) ORDER BY id FOR UPDATE;
 IF EXISTS (SELECT 1 FROM dataset_seals WHERE version_id IN (old_version,new_version)) THEN
   RAISE EXCEPTION 'sealed dataset cases are immutable' USING ERRCODE='23514';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;
CREATE FUNCTION tf_guard_dataset_seal() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP <> 'INSERT' THEN
   RAISE EXCEPTION 'dataset seal is immutable' USING ERRCODE='23514';
 END IF;
 PERFORM id FROM dataset_versions WHERE id=NEW.version_id AND project_id=NEW.project_id FOR UPDATE;
 RETURN NEW;
END $$;
CREATE FUNCTION tf_guard_annotation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE owner_id uuid; target_case uuid; target_project uuid;
BEGIN
 IF TG_OP='DELETE' THEN target_case:=OLD.case_id; target_project:=OLD.project_id;
 ELSE target_case:=NEW.case_id; target_project:=NEW.project_id; END IF;
 IF TG_OP='UPDATE' THEN
   IF EXISTS (SELECT 1 FROM dataset_cases c JOIN dataset_seals s ON s.version_id=c.dataset_version_id
              WHERE c.id=OLD.case_id AND c.project_id=OLD.project_id) THEN
     RAISE EXCEPTION 'sealed dataset annotation is append-only' USING ERRCODE='23514';
   END IF;
 END IF;
 SELECT s.author_id INTO owner_id FROM dataset_cases c JOIN dataset_seals s ON s.version_id=c.dataset_version_id
 WHERE c.id=target_case AND c.project_id=target_project;
 IF owner_id IS NOT NULL THEN
   IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'sealed dataset annotation is append-only' USING ERRCODE='23514'; END IF;
   IF NEW.reviewer_id=owner_id THEN RAISE EXCEPTION 'author cannot independently review own version' USING ERRCODE='23514'; END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;
"""
TRIGGERS = (
 ("tf_version_guard","dataset_versions","UPDATE OR DELETE","tf_guard_dataset_version"),
 ("tf_case_guard","dataset_cases","INSERT OR UPDATE OR DELETE","tf_guard_dataset_case"),
 ("tf_seal_guard","dataset_seals","INSERT OR UPDATE OR DELETE","tf_guard_dataset_seal"),
 ("tf_annotation_guard","human_annotations","INSERT OR UPDATE OR DELETE","tf_guard_annotation"),
)

def upgrade():
    dataset_seals.create(bind=op.get_bind(),checkfirst=False)
    # SQLAlchemy/psycopg accepts each function separately; no parameterized multi-command execution.
    for statement in FUNCTIONS.strip().split("END $$;"):
        if statement.strip():
            op.execute(statement+"END $$;")
    for trigger,table,events,function in TRIGGERS:
        op.execute(f"CREATE TRIGGER {trigger} BEFORE {events} ON {table} FOR EACH ROW EXECUTE FUNCTION {function}()")

def downgrade():
    for trigger,table,events,function in reversed(TRIGGERS):
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
        op.execute(f"DROP FUNCTION {function}()")
    dataset_seals.drop(bind=op.get_bind(),checkfirst=False)
