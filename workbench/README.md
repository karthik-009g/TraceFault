# TraceFault local workbench

The workbench is a Next.js TypeScript static export, served by the existing FastAPI app at /workbench/. It is not a production login system or live provider integration.

From this folder, install dependencies and build:

    npm install
    npm run typecheck
    npm run build

From repository root (after generating the synthetic Compose environment):

    python scripts/bootstrap_env.py
    docker compose -f compose.yaml -f compose.workbench.yaml up --build -d --wait
    docker compose exec api python -m tracefault.runtime demo-token

Open http://127.0.0.1:8000/workbench/ (or your configured TF_PORT) and paste the short-lived demo bearer token. Tokens stay in memory, not browser storage or cookies. Sign out or reload to discard them.

The only supported execution profile is the fixed, two-case synthetic workbench fixture. It is intentionally possible to create an independently labeled case that fails. Existing SQL/RAG/agent/ML labs are not yet dispatched through this workbench. Reviewer annotations are scoped and retain provenance, not automatic human ground truth. Never deploy the development server publicly. The static export has no Next.js server runtime; the local CSP permits Next bootstrap inline scripts and is not a production CSP. Review dependency security updates and pin the generated lock before any release.
