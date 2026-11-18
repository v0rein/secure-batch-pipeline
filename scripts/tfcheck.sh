#!/usr/bin/env bash
# Offline Terraform gate: fmt, init+validate, Checkov, via pinned Docker images.
# Exits non-zero if any step fails. No AWS credentials needed.
set -uo pipefail
cd "$(dirname "$0")/.."
TF=hashicorp/terraform:1.17.2@sha256:6e9c1e647c31a960dc9b59e13272f9111d90010c10b717f77ffb324767660475
CK=bridgecrew/checkov:3.4.5@sha256:122602cf32cc72286155d39f1f234b7b594818f7b8d7fdf490701620e521368b
tf() { MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD/terraform:/w" -w /w "$TF" "$@"; }

declare -A rc
tf fmt -check -recursive;                 rc[fmt]=$?
tf init -backend=false -input=false;      rc[init]=$?
if [ "${rc[init]}" -eq 0 ]; then tf validate; rc[validate]=$?; else rc[validate]=skipped; fi
# CKV_SKIP_PACKAGE_UPDATE_CHECK: no PyPI version-check network call.
MSYS_NO_PATHCONV=1 docker run --rm -e CKV_SKIP_PACKAGE_UPDATE_CHECK=True \
  -v "$PWD:/w" -w /w "$CK" -d terraform --framework terraform --quiet --compact
rc[checkov]=$?

fail=0
echo "--- summary ---"
for s in fmt init validate checkov; do
  echo "$s: ${rc[$s]}"
  [ "${rc[$s]}" = 0 ] || fail=1
done
exit $fail
