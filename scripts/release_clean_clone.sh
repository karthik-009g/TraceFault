#!/usr/bin/env bash
# One-command full local stack drill with isolated Compose project and volumes.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
head="$(git -C "$root" rev-parse HEAD)"
mkdir -p "$1"
out="$(realpath "$1")"
tmp="$(mktemp -d)"
project="tf-release-$$"
clone="$tmp/clone"
compose(){ docker compose --project-name "$project" -f compose.yaml -f compose.workbench.yaml "$@"; }
cleanup(){
  if [ -d "$clone" ]; then (cd "$clone"; compose down -v --remove-orphans >/dev/null 2>&1 || true);fi
  rm -rf "$tmp"
}
trap cleanup EXIT
git clone --quiet --no-hardlinks --local "$root" "$clone"
cd "$clone"
git checkout --quiet --detach "$head"
git rev-parse HEAD > "$out/tested-sha.txt"
git status --porcelain > "$out/initial-status.txt"
test ! -s "$out/initial-status.txt"
(
 cd workbench
 npm install --package-lock-only --ignore-scripts --no-audit --no-fund
 echo '4beeb322268d37c1bdb7b0f25acc61060e63d23dd6a0e6aac817e7db9f7c17bc  package-lock.json' | sha256sum -c -
 npm ci --ignore-scripts --no-audit --no-fund
 npm run typecheck
 npm run build
) 2>&1 | tee "$out/frontend-build.txt"
python scripts/bootstrap_env.py --port 18081
compose config --images | tee "$out/images.txt"
compose up --build -d --wait --wait-timeout 120 2>&1 | tee "$out/startup.txt"
compose exec -T api python - /app/requirements.lock < scripts/verify_runtime_lock.py | tee "$out/runtime-lock.txt"
compose exec -T api python -m tracefault.runtime doctor | tee "$out/doctor.txt"
compose exec -T worker python -m tracefault.runtime doctor --worker | tee -a "$out/doctor.txt"
compose exec -T api python - < scripts/verify_compose_smoke.py | tee "$out/smoke.txt"
compose port api 8000 | tee "$out/host-port.txt"
grep -Fxq '127.0.0.1:18081' "$out/host-port.txt"
for service in postgres redis worker; do
  cid="$(compose ps -q "$service")"
  test -n "$cid"
  docker inspect --format '{{json .NetworkSettings.Networks}}' "$cid" | python -c 'import json,sys; n=json.load(sys.stdin); assert len(n)==1 and next(iter(n)).endswith("_internal"), n.keys()'
done
curl --retry 4 --retry-connrefused --retry-delay 1 -fsS http://127.0.0.1:18081/workbench/ > "$tmp/index.html"
python - "$tmp/index.html" "$out" <<'PY'
import hashlib,json,re,sys,urllib.request
from pathlib import Path
p,out=map(Path,sys.argv[1:]);data=p.read_bytes();html=data.decode()
assert "TraceFault" in html
assets=sorted(set(re.findall(r'(?:src|href)="(/workbench/_next/[^"]+\.(?:js|css))"',html)))
assert assets
items=[]
for asset in assets:
    with urllib.request.urlopen("http://127.0.0.1:18081"+asset,timeout=15) as response:
        raw=response.read();assert response.status==200 and raw
        items.append({"path":asset,"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest()})
(out/"frontend-assets.json").write_text(json.dumps({"index_sha256":hashlib.sha256(data).hexdigest(),"assets":items},indent=2)+"\n")
PY
compose stop redis
if compose exec -T api python -m tracefault.runtime doctor > "$out/redis-down.txt"; then echo "doctor falsely healthy";exit 1;fi
grep -q '"redis": false' "$out/redis-down.txt"
compose up -d --wait --wait-timeout 90
compose down
compose up -d --no-build --wait --wait-timeout 90
compose exec -T api python - < scripts/verify_compose_smoke.py | tee "$out/restart.txt"
cmp "$out/smoke.txt" "$out/restart.txt"
curl -fsS http://127.0.0.1:18081/workbench/ > "$tmp/restart-index.html"
cmp "$tmp/index.html" "$tmp/restart-index.html"
# Next writes generated type declarations and adds a generated type glob.
# Record exact drift, reject any other tracked modification, then restore only
# those generated files before the strict clean-tree check.
git diff --name-only HEAD -- > "$out/build-drift-paths.txt"
python - "$out/build-drift-paths.txt" <<'PY'
from pathlib import Path
import sys
actual=set(Path(sys.argv[1]).read_text().splitlines())
allowed={"workbench/next-env.d.ts","workbench/tsconfig.json"}
assert actual<=allowed, "unexpected tracked source drift: "+str(sorted(actual-allowed))
PY
git diff HEAD -- workbench/next-env.d.ts workbench/tsconfig.json > "$out/generated-types-drift.patch"
git restore --source=HEAD --worktree -- workbench/next-env.d.ts workbench/tsconfig.json
git diff --exit-code HEAD --
printf '%s\n' 'TF081 clean clone: static UI assets, real durable fixture, dependency failure and persistent restart verified.' | tee "$out/result.txt"
