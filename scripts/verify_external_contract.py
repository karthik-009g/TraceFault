"""Read-only verification of a pinned external SUT contract; never import target code."""

import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path


def verify(repository, manifest_file, output):
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repository), *args])

    revision = manifest["source_revision"]
    assert git("rev-parse", revision).decode().strip() == revision
    assert git("rev-parse", revision + "^{tree}").decode().strip() == manifest["source_tree"]
    sources = {}
    verified = []
    for path, expected in manifest["source_files"].items():
        data = git("show", f"{revision}:{path}")
        actual = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
        assert actual == expected, path
        sources[path.removeprefix("expo_project/")] = data.decode("utf-8")
        if path.endswith(".py"):
            ast.parse(data, filename=path)
        verified.append({"path": path, "git_blob_sha1": actual, "sha256": hashlib.sha256(data).hexdigest()})

    checks = []

    def contains(label, path, *markers):
        assert all(marker in sources[path] for marker in markers), label
        checks.append(label)

    contains("health_route", "backend/app/main.py", '@app.get("/health")', 'return {"status": "ok"}')
    contains("router_prefix", "backend/app/core/config.py", 'api_v1_prefix: str = "/api/v1"')
    contains("router_registration", "backend/app/api/v1/router.py", "api_router.include_router(query_router)")
    contains("router_mount", "backend/app/main.py", "app.include_router(api_router, prefix=settings.api_v1_prefix)")
    contains("sql_query_route", "backend/app/api/v1/query.py", '@router.post("/query")', 'Depends(require_employee)', "payload.question", 'status_code=400')
    contains("sql_request_schema", "backend/app/schemas/query.py", "class NLQueryRequest(BaseModel):", "question: str")
    contains("login_route", "backend/app/api/v1/auth.py", 'prefix="/auth"', '@router.post("/login"', "return TokenResponse(access_token=token)")
    contains("login_schema", "backend/app/schemas/auth.py", "class LoginRequest", "organisation: str", "email: EmailStr", "password: str", "access_token: str")
    contains("employee_auth", "backend/app/core/dependencies.py", "OAuth2PasswordBearer", 'current_user.role != "employee"', "status_code=403", "HTTP_401_UNAUTHORIZED")
    contains("query_response_contract", "backend/app/services/ai_query_service.py", '"generated_sql": generated_sql', '"columns": columns', '"rows": rows', '"execution_time": execution_time')
    contains("direct_answer_no_sql", "backend/app/services/query_service.py", 'return "", direct.get("rows", []), 0.0')
    contains("scope_selection", "backend/app/services/query_service.py", "org_connection_ids.intersection(query_allowed_ids)", "allowed_tables=selected_allowed_tables")
    contains("execution_trace_boundaries", "backend/app/services/agentic_query_service.py", "ensure_safe_sql(generated_sql)", "conn.execute(text(generated_sql))", '"agentic_trace": {', '"generated_sql": generated_sql')
    contains("target_guardrail", "backend/app/services/sql_guardrails.py", "def ensure_safe_sql", "UNSAFE_PATTERN.search(statement)")
    contains("chat_is_separate", "frontend/app/api/chat/route.ts", "/api/proxy/system-assistant/chat", "user_query: query", "status: backendResponse.status")
    contains("assistant_route", "backend/app/api/v1/system_assistant.py", 'prefix="/system-assistant"', '@router.post("/chat"', "Depends(get_current_user)")
    contains("assistant_schema", "backend/app/schemas/system_assistant.py", "user_query: str", "message: str", "data: dict", "next_steps: list[str]")
    result = {
        "source_revision": revision, "source_tree": manifest["source_tree"],
        "mode": "STATIC_SOURCE_ONLY", "verified_blobs": verified, "contract_checks": checks,
        "runtime_verified": False, "application_calls": 0, "target_code_imported": False,
        "trace_visibility": "query response exposes final SQL/rows/duration, not all execution stages",
    }
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"revision": revision, "blobs_verified": len(verified), "contract_checks_passed": len(checks), "runtime_verified": False, "application_calls": 0}, sort_keys=True))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: verify_external_contract.py REPOSITORY MANIFEST OUTPUT")
    verify(*(Path(value).resolve() for value in sys.argv[1:]))
