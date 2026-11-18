#!/usr/bin/env bash
# Run the three offline Terraform checks via pinned Docker images.
set -uo pipefail
cd "$(dirname "$0")/.."
TF=hashicorp/terraform:1.17.2@sha256:6e9c1e647c31a960dc9b59e13272f9111d90010c10b717f77ffb324767660475
CK=bridgecrew/checkov:3.4.5@sha256:122602cf32cc72286155d39f1f234b7b594818f7b8d7fdf490701620e521368b
tf() { MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD/terraform:/w" -w /w "$TF" "$@"; }
tf fmt -check -recursive; echo "fmt exit=$?"
tf init -backend=false -input=false >/dev/null; tf validate; echo "validate exit=$?"
MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD:/w" -w /w "$CK" -d terraform --framework terraform --quiet --compact
echo "checkov exit=$?"
