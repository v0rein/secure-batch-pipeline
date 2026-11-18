"""Offline guardrails for the Terraform code (full checks: scripts/tfcheck.sh)."""
import re
from pathlib import Path

TF = Path(__file__).resolve().parents[2] / "terraform"


def _text(name):
    return (TF / name).read_text(encoding="utf-8")


def test_no_wildcard_actions_or_privileged_services():
    src = _text("main.tf")
    assert not re.search(r'"(s3|iam|ec2|\*)[:*]*\*"', src), "wildcard action"
    assert not re.search(r'"(iam|ec2):', src), "iam/ec2 action granted"


def test_pipeline_policy_has_no_star_resource():
    src = _text("main.tf")
    block = src.split('data "aws_iam_policy_document" "pipeline"')[1].split("resource ")[0]
    assert "resources" in block
    assert not re.search(r'resources\s*=\s*\[\s*"\*"', block)


def test_oidc_trust_pins_aud_and_sub():
    src = _text("main.tf")
    assert 'token.actions.githubusercontent.com:aud"' in src
    assert 'values   = ["sts.amazonaws.com"]' in src
    assert 'repo:${var.github_repo}:ref:refs/heads/main' in src
    assert 'repo:${var.github_repo}:*' not in src


def test_variable_validation_and_backend():
    v = _text("variables.tf")
    assert "^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$" in v
    assert "^[a-z0-9-]{3,24}$" in v
    b = _text("backend.tf")
    assert "use_lockfile = true" in b and "encrypt      = true" in b
    assert not re.search(r'^\s*(bucket|key|region)\s*=', b, re.M)


def test_every_skip_has_a_reason():
    for line in _text("main.tf").splitlines():
        if "checkov:skip" in line:
            assert re.search(r"checkov:skip=[\w]+:\S.{10,}", line), line
