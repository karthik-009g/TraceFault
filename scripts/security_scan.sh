#!/usr/bin/env bash
# Isolated scanner: no Docker socket, no credentials, read-only inputs.
set -euo pipefail
mkdir -p "$1"
out="$(realpath "$1")"
private="$(mktemp -d)"
cache="tf-trivy-cache-$$"
cleanup(){ docker volume rm "$cache" >/dev/null 2>&1 || true; rm -rf "$private"; }
trap cleanup EXIT
scanner=ghcr.io/aquasecurity/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36
docker pull "$scanner" >/dev/null
docker volume create "$cache" >/dev/null
mkdir -p "$private/source" "$private/deps" "$private/canary" "$private/reports"
git archive HEAD | tar -x -C "$private/source"
cp requirements.lock "$private/deps/requirements.txt"
cp workbench/package-lock.json "$private/deps/package-lock.json"
echo "4beeb322268d37c1bdb7b0f25acc61060e63d23dd6a0e6aac817e7db9f7c17bc  $private/deps/package-lock.json" | sha256sum -c -
scan(){
  local net="$1";shift
  docker run --rm --network "$net" --cap-drop ALL --security-opt no-new-privileges \
    --read-only --tmpfs /tmp:rw,noexec,nosuid,nodev,size=512m \
    -v "$cache:/cache" -v "$private:/scan:ro" -v "$private/reports:/private:rw" -v "$out:/out:rw" \
    "$scanner" --cache-dir /cache "$@"
}
printf '%s\n' "$scanner" > "$out/scanner-image.txt"
scan bridge image --download-db-only --timeout 5m
scan none --version > "$out/scanner-version.txt"
scan none fs --scanners vuln --offline-scan --skip-db-update --skip-java-db-update --format json --output /out/source-dependencies.json /scan/deps
# Raw secret outputs stay in private scratch, not public artifacts or logs.
scan none fs --scanners secret --format json --output /private/source-secrets.json /scan/source > "$private/source-secret.log" 2>&1 || { echo "source secret scanner unavailable";exit 1; }
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$private/canary/synthetic-private-key.pem" > /dev/null 2>&1
scan none fs --scanners secret --format json --output /private/canary-secrets.json /scan/canary > "$private/canary-secret.log" 2>&1 || { echo "secret control scan unavailable";exit 1; }
app=tracefault-release-audit:local
docker build -t "$app" . >/dev/null
postgres=postgres:16@sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a
redis=redis:7@sha256:6b645a37f49b0546582468706b32e71a8b7fbb5ba4583d0f9e27a8004716b738
scan_image(){
  local name="$1" image="$2"
  if [ "$image" != "$app" ]; then docker pull "$image" >/dev/null; fi
  docker image inspect --format '{{.Id}} {{json .RepoDigests}}' "$image" > "$out/$name-identity.txt"
  docker save "$image" -o "$private/image.tar"
  scan none image --input /scan/image.tar --scanners vuln --offline-scan --skip-db-update --skip-java-db-update --timeout 5m --format json --output "/out/$name.json"
  scan none image --input /scan/image.tar --scanners vuln --offline-scan --skip-db-update --skip-java-db-update --timeout 5m --format cyclonedx --output "/out/$name-sbom.json"
  rm "$private/image.tar"
}
scan_image app-image "$app"
scan_image postgres-image "$postgres"
scan_image redis-image "$redis"
python scripts/security_summary.py --directory "$out" --private "$private/reports"
