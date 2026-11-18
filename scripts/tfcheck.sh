#!/usr/bin/env bash
# Offline Terraform gate: fmt, init+validate, Checkov, via pinned Docker images.
# Exits non-zero if any step fails. No AWS credentials needed.
# Scalar variables, not an associative array: bash 3.2 (macOS) has no `declare -A`, and there an indexed write to
# element 0 would silently report success.
set -uo pipefail
cd "$(dirname "$0")/.."
TF=hashicorp/terraform:1.17.2@sha256:6e9c1e647c31a960dc9b59e13272f9111d90010c10b717f77ffb324767660475
CK=bridgecrew/checkov:3.4.5@sha256:122602cf32cc72286155d39f1f234b7b594818f7b8d7fdf490701620e521368b
# TF_DIR: the directory to check, relative to the repo root (default: terraform). Overridable so a broken copy can be
# used to test this script.
TF_DIR="${TF_DIR:-terraform}"
tf() { MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD/$TF_DIR:/w" -w /w "$TF" "$@"; }

tf fmt -check -recursive;                 rc_fmt=$?
tf init -backend=false -input=false;      rc_init=$?
if [ "$rc_init" -eq 0 ]; then tf validate; rc_validate=$?; else rc_validate=skipped; fi
# CKV_SKIP_PACKAGE_UPDATE_CHECK: no PyPI version-check network call.
MSYS_NO_PATHCONV=1 docker run --rm -e CKV_SKIP_PACKAGE_UPDATE_CHECK=True \
  -v "$PWD:/w" -w /w "$CK" -d "$TF_DIR" --framework terraform --quiet --compact
rc_checkov=$?

fail=0
echo "--- summary ---"
echo "fmt: $rc_fmt";           [ "$rc_fmt" = 0 ] || fail=1
echo "init: $rc_init";         [ "$rc_init" = 0 ] || fail=1
echo "validate: $rc_validate"; [ "$rc_validate" = 0 ] || fail=1
echo "checkov: $rc_checkov";   [ "$rc_checkov" = 0 ] || fail=1
exit $fail
