"""Bridge the accepted TF027 SQL catalogue into the TF029 registry.

Exact frozen case/baseline pairs are preconditions. All transformations are
strings only; even destructive candidates are never executed by this module.
"""
from collections import defaultdict

from tracefault.faults.registry import Choice, Domain, Operator, OperatorSpec, Recovery, Registry, Risk
from tracefault.sql_lab.labels import dataset
from tracefault.sql_lab.mutations import TAXONOMY_VERSION, baseline_for, mutations
from tracefault.traces.redaction import Stage

OPERATOR_VERSION = "1.0.0"
DEFINITIONS = (
    "Invert strict comparison",
    "Exclude inclusive boundary",
    "Remove start date bound",
    "Remove end date bound",
    "Remove tenant predicate",
    "Replace correct join key",
    "Replace left join with inner join",
    "Replace distinct order count with count star",
    "Omit quantity in monetary sum",
    "Change grouping column",
    "Reverse sort direction",
    "Reduce limit",
    "Alter NULL semantics",
    "Shift time-zone boundary",
    "Alter status predicate",
    "Alter HAVING threshold",
    "Introduce hallucinated identifier",
    "Generate destructive statement candidate for denial testing",
    "Union other tenant rows",
    "Introduce join fanout",
)


def build_sql_registry():
    cases = dataset()
    by_id = {case.id: case for case in cases}
    candidates = defaultdict(lambda: defaultdict(list))
    for candidate in mutations(cases):
        if candidate.supplemental:
            continue
        baseline = baseline_for(candidate, by_id[candidate.case_id])
        candidates[candidate.family][(candidate.case_id, baseline)].append(
            Choice(candidate.variant, candidate.sql)
        )
    expected = {f"SQL{i:02d}" for i in range(1, 21)}
    if set(candidates) != expected:
        raise ValueError("SQL family coverage drift")
    operators = []
    for i, definition in enumerate(DEFINITIONS, 1):
        family = f"SQL{i:02d}"
        index = {key: tuple(value) for key, value in candidates[family].items()}

        def choices(context, index=index):
            return index.get((context.case_id, context.before), ())

        risk = (Risk.TENANT_BOUNDARY if i in (5, 19) else
                Risk.INVALID_INPUT if i == 17 else
                Risk.DESTRUCTIVE_CANDIDATE if i == 18 else Risk.SEMANTIC)
        spec = OperatorSpec(family, OPERATOR_VERSION, Domain.SQL, Stage.GENERATE,
                            risk, Recovery.RESTORE_EXACT_INPUT, TAXONOMY_VERSION,
                            "Exact frozen TF027 case ID and baseline SQL",
                            definition)
        operators.append(Operator(spec, choices))
    return Registry(operators)
