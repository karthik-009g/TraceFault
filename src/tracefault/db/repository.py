"""Persist validated records and normalized evidence lineage atomically.

Call inside an explicit SQLAlchemy transaction. These primitives do not
authorize requests; authorization and lifecycle orchestration are later tasks.
"""
from functools import wraps
from uuid import UUID, uuid4
from sqlalchemy import select
from tracefault.core.contracts import RunManifest, CaseRecord
from tracefault.db.models import tables as t


def _one(conn, name, **filters):
    table = t[name]
    return conn.execute(select(table).filter_by(**filters)).mappings().one()


def _insert(conn, name, **values):
    conn.execute(t[name].insert().values(**values))


def atomic(fn):
    @wraps(fn)
    def wrapped(conn, *args, **kwargs):
        if not conn.in_transaction():
            raise ValueError("explicit outer transaction required")
        with conn.begin_nested():
            return fn(conn, *args, **kwargs)
    return wrapped


@atomic
def persist_manifest(conn, manifest: RunManifest, *, experiment_id: UUID,
                     environment_id: UUID, sut_version_id: UUID):
    manifest = RunManifest.model_validate(manifest.model_dump(mode="json"))
    project_id = UUID(manifest.project_id)
    version_id = UUID(manifest.dataset.id)
    version = _one(conn, "dataset_versions", project_id=project_id, id=version_id)
    if version["content_sha256"] != manifest.dataset.sha256:
        raise ValueError("dataset hash differs from persisted version")
    sut = _one(conn, "sut_versions", project_id=project_id, id=sut_version_id)
    adapter = _one(conn, "sut_adapters", project_id=project_id, id=sut["adapter_id"])
    if sut["version"] != manifest.sut.version or adapter["adapter_key"] != manifest.sut.adapter:
        raise ValueError("SUT identity differs from persisted version")
    environment = _one(conn, "environment_snapshots", project_id=project_id, id=environment_id)
    if environment["manifest"] != manifest.environment.model_dump(mode="json"):
        raise ValueError("environment snapshot differs from manifest")
    _insert(conn, "runs", id=manifest.run_id, project_id=project_id,
            experiment_id=experiment_id, dataset_version_id=version_id,
            environment_id=environment_id, sut_version_id=sut_version_id,
            source_run_id=manifest.source_run_id, mode=manifest.execution_mode.value,
            purpose=manifest.purpose.value, status="CREATED", manifest=manifest.model_dump(mode="json"))
    return manifest.run_id


@atomic
def persist_case(conn, project_id: UUID, record: CaseRecord):
    record = CaseRecord.model_validate(record.model_dump(mode="json"))
    run = _one(conn, "runs", project_id=project_id, id=record.run_id)
    manifest = RunManifest.model_validate(run["manifest"])
    record.validate_against_manifest(manifest)
    case = _one(conn, "dataset_cases", project_id=project_id,
                dataset_version_id=run["dataset_version_id"], case_key=record.case_id)
    if case["split"] != record.split.value:
        raise ValueError("case split differs from frozen dataset")
    execution_id = uuid4()
    _insert(conn, "case_executions", id=execution_id, project_id=project_id,
            run_id=record.run_id, case_id=case["id"], dataset_version_id=run["dataset_version_id"],
            execution_status=record.execution_status.value, evaluation_status=record.evaluation_status.value,
            oracle_verdict=record.oracle_verdict.value, retry_count=record.retry_count,
            record=record.model_dump(mode="json"))
    for evidence in record.evidence:
        _insert(conn, "evidence_objects", id=evidence.evidence_id, project_id=project_id,
                case_execution_id=execution_id, content_sha256=evidence.sha256,
                media_type=evidence.media_type, grade=evidence.grade.value)
    for result_table, link_table, items in (
        ("oracle_results", "oracle_evidence_links", record.oracle_observations),
        ("judge_results", "judge_evidence_links", record.judge_outputs),
    ):
        for assessment in items:
            evaluator = _one(conn, "evaluators", project_id=project_id, evaluator_key=assessment.evaluator_id)
            if result_table == "oracle_results" and evaluator["kind"] not in {"ORACLE", "BASELINE", "HUMAN"}:
                raise ValueError("judge cannot be persisted as an independent oracle")
            version = _one(conn, "evaluator_versions", project_id=project_id,
                           evaluator_id=evaluator["id"], version_sha256=assessment.evaluator_version)
            result_id = uuid4()
            _insert(conn, result_table, id=result_id, project_id=project_id, case_execution_id=execution_id,
                    evaluator_version_id=version["id"], status=assessment.status.value,
                    verdict=assessment.verdict.value, result=assessment.model_dump(mode="json"))
            for evidence_id in assessment.evidence_ids:
                _insert(conn, link_table, id=uuid4(), project_id=project_id,
                        case_execution_id=execution_id, result_id=result_id, evidence_id=evidence_id)
    return execution_id


def load_case(conn, project_id: UUID, execution_id: UUID) -> CaseRecord:
    item = _one(conn, "case_executions", project_id=project_id, id=execution_id)
    return CaseRecord.model_validate(item["record"])
