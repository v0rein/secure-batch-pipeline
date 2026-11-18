"""Offline guardrails for the Terraform IAM code (full checks: scripts/tfcheck.sh).

check() parses the policy documents out of the .tf text (whitespace-insensitive) and
returns a list of problems. Negative tests mutate a copy of the text with each known
widening and assert check() flags it, so the guardrail is proven able to fail.
"""
import re
from pathlib import Path

import pytest

TF = Path(__file__).resolve().parents[2] / "terraform"
ACTION_OK = re.compile(r'^"[a-z0-9]+:[A-Za-z]+"$')


def _strip_comments(src):
    return re.sub(r"(?m)^\s*#.*$", "", src)


def _match(src, open_idx, o, c):
    """Index of the bracket closing the one at open_idx (quotes respected)."""
    depth, in_str, i = 0, False, open_idx
    while i < len(src):
        ch = src[i]
        if ch == '"' and src[i - 1] != "\\":
            in_str = not in_str
        elif not in_str:
            depth += ch == o
            depth -= ch == c
            if depth == 0:
                return i
        i += 1
    raise ValueError("unbalanced")


def _blocks(src, header):
    """Bodies of every `header ... {` block in src."""
    out = []
    for m in re.finditer(header + r"\s*\{", src):
        end = _match(src, m.end() - 1, "{", "}")
        out.append(src[m.end():end])
    return out


def _items(body, attr):
    """Top-level comma-separated items of `attr = [ ... ]`, spaces removed."""
    m = re.search(r"(?m)^\s*" + attr + r"\s*=\s*\[", body)
    if not m:
        return None
    end = _match(body, m.end() - 1, "[", "]")
    inner, items, depth, in_str, cur = body[m.end():end], [], 0, False, ""
    for ch in inner:
        if ch == '"':
            in_str = not in_str
        if not in_str:
            depth += ch in "[({"
            depth -= ch in "])}"
            if ch == "," and depth == 0:
                items.append(cur)
                cur = ""
                continue
        cur += ch
    items.append(cur)
    return ["".join(i.split()) if not i.strip().startswith('"') else i.strip() for i in items if i.strip()]


def _scalar(body, attr):
    m = re.search(r"(?m)^\s*" + attr + r'\s*=\s*("[^"\n]*")', body)
    return m.group(1) if m else None


def _statements(src, doc):
    (body,) = _blocks(src, r'data\s+"aws_iam_policy_document"\s+"' + doc + '"')
    return _blocks(body, r"(?m)^\s*statement")


def _conditions(stmt):
    return [
        {"test": _scalar(c, "test"), "var": _scalar(c, "variable"), "values": _items(c, "values")}
        for c in _blocks(stmt, r"(?m)^\s*condition")
    ]


def check(src):
    """Return a list of guardrail violations in the concatenated .tf text."""
    src = _strip_comments(src)
    bad = []

    # 1. actions in write/plan policies: service:Name only, no wildcards.
    for doc in ("pipeline", "plan"):
        for st in _statements(src, doc):
            for a in _items(st, "actions") or []:
                if not ACTION_OK.match(a):
                    bad.append(f"{doc}: action not service:Name: {a}")

    # 2. write policy resources: bucket ARNs, their /* objects, or the key ARN.
    allowed = {"".join(x.split()) for x in (
        "for b in aws_s3_bucket.data : b.arn",
        'for b in aws_s3_bucket.data : "${b.arn}/*"',
        "aws_kms_key.data.arn",
    )}
    for st in _statements(src, "pipeline"):
        for r in _items(st, "resources") or ["<missing>"]:
            if r not in allowed:
                bad.append(f"pipeline: resource not allowed: {r}")

    # 2b. the IAM statement that grants the key is what limits it (the key policy's root statement delegates to IAM),
    # so it must carry the ViaService and CallerAccount conditions itself, in the key policy too.
    for doc, sid in (("pipeline", '"UseDataKey"'), ("kms", '"PipelineRoleUse"')):
        (st,) = [s for s in _statements(src, doc) if _scalar(s, "sid") == sid]
        conds = {c["var"]: c for c in _conditions(st)}
        via = conds.get('"kms:ViaService"')
        acct = conds.get('"kms:CallerAccount"')
        if not via or via["test"] != '"StringEquals"' or via["values"] != ['"s3.${var.region}.amazonaws.com"']:
            bad.append(f"{doc}: {sid} lacks kms:ViaService = s3.<region>.amazonaws.com")
        if not acct or acct["test"] != '"StringEquals"' or acct["values"] != ["data.aws_caller_identity.current.account_id"]:
            bad.append(f"{doc}: {sid} lacks kms:CallerAccount = this account")

    # 3. plan policy: read-only, never "*" resource.
    for st in _statements(src, "plan"):
        for a in _items(st, "actions") or []:
            if re.search(r'"(s3|iam|kms|[a-z0-9]+):(Put|Delete|Create|Update|Attach|Detach|Pass|Decrypt|GenerateDataKey|Encrypt|ReEncrypt)', a):
                bad.append(f"plan: write/crypto action: {a}")
        for r in _items(st, "resources") or ["<missing>"]:
            if "*" in r.replace("${", "").replace("}/*", ""):
                bad.append(f"plan: wildcard resource: {r}")

    # 4. trust statements: StringEquals only, exact aud/sub.
    expect_sub = {
        "write_trust": ['"repo:${var.github_repo}:ref:refs/heads/main"'],
        "plan_trust": ['"repo:${var.github_repo}:pull_request"'],
    }
    for doc, sub in expect_sub.items():
        (st,) = _statements(src, doc)
        conds = {c["var"]: c for c in _conditions(st)}
        for c in conds.values():
            if c["test"] != '"StringEquals"':
                bad.append(f"{doc}: condition not StringEquals: {c['var']}")
        aud = conds.get('"${local.oidc_host}:aud"')
        if not aud or aud["values"] != ['"sts.amazonaws.com"']:
            bad.append(f"{doc}: aud not pinned to sts.amazonaws.com")
        s = conds.get('"${local.oidc_host}:sub"')
        if not s or s["values"] != sub:
            bad.append(f"{doc}: sub not exactly {sub}")
    wf = {c["var"]: c for c in _conditions(_statements(src, "write_trust")[0])}
    ref = wf.get('"${local.oidc_host}:job_workflow_ref"')
    if not ref or ref["values"] != ["local.write_workflow_ref"]:
        bad.append("write_trust: job_workflow_ref not pinned")
    if "pull_request" in "".join(sum([c["values"] or [] for c in wf.values()], [])):
        bad.append("write_trust: trusts pull_request")

    # 5. wildcard principals only in Deny statements (bucket policy).
    for body in _blocks(src, r'data\s+"aws_iam_policy_document"\s+"[a-z_]+"'):
        for st in _blocks(body, r"(?m)^\s*statement"):
            wild = any('"*"' in (_items(p, "identifiers") or []) for p in _blocks(st, r"(?m)^\s*principals"))
            if wild and _scalar(st, "effect") != '"Deny"':
                bad.append("wildcard principal outside a Deny statement")

    # 6. every bucket policy denies plain HTTP.
    if "aws:SecureTransport" not in src:
        bad.append("no aws:SecureTransport deny")
    return bad


def _read():
    return "\n".join((TF / n).read_text(encoding="utf-8") for n in ("main.tf", "iam.tf"))


def test_committed_terraform_passes_guardrails():
    assert check(_read()) == []


def _sub(pattern, repl, count=1):
    def mut(src):
        out, n = re.subn(pattern, repl, src, count=count)
        assert n >= 1, f"mutation did not apply: {pattern}"
        return out
    return mut


MUTATIONS = {
    "bare *": _sub(r'"s3:GetObject", "s3:PutObject", "s3:DeleteObject"', '"*"'),
    "s3:Get*": _sub(r'"s3:GetObject"', '"s3:Get*"'),
    "s3:Put*": _sub(r'"s3:PutObject"', '"s3:Put*"'),
    "kms:* in pipeline": _sub(r'actions\s*=\s*\["kms:Decrypt",\s*"kms:GenerateDataKey",\s*"kms:DescribeKey"\]', 'actions = ["kms:*"]'),
    "extra * resource": _sub(r"resources\s*=\s*\[aws_kms_key\.data\.arn\]", 'resources = [aws_kms_key.data.arn, "*"]'),
    "StringLike": _sub(r'test\s*=\s*"StringEquals"', 'test = "StringLike"', count=0),
    "sub wildcard": _sub(r'"repo:\$\{var\.github_repo\}:ref:refs/heads/main"', '"repo:${var.github_repo}*"'),
    "pull_request in write role": _sub(
        r'values\s*=\s*\["repo:\$\{var\.github_repo\}:ref:refs/heads/main"\]',
        'values = ["repo:${var.github_repo}:ref:refs/heads/main", "repo:${var.github_repo}:pull_request"]'),
    "pull_request removed from plan": _sub(r':pull_request"', ':push"'),
    "wildcard principal in trust": _sub(r"identifiers\s*=\s*\[aws_iam_openid_connect_provider\.github\.arn\]", 'identifiers = ["*"]'),
    "aud changed": _sub(r'values\s*=\s*\["sts\.amazonaws\.com"\]', 'values = ["example.com"]'),
    "workflow pin dropped": _sub(r":job_workflow_ref", ":foo"),
    "plan can put": _sub(r'"s3:GetReplicationConfiguration",', '"s3:GetReplicationConfiguration", "s3:PutObject",'),
    "plan can decrypt": _sub(r'"kms:GetKeyPolicy"', '"kms:Decrypt"'),
    "plan can delete": _sub(r'"iam:GetRole"', '"iam:DeleteRole"'),
    "IAM UseDataKey loses ViaService": _sub(r'(?s)(sid\s*=\s*"UseDataKey".*?variable\s*=\s*")kms:ViaService"', r'\g<1>kms:Other"'),
    "IAM UseDataKey loses CallerAccount": _sub(r'(?s)(sid\s*=\s*"UseDataKey".*?variable\s*=\s*")kms:CallerAccount"', r'\g<1>kms:Other"'),
    "IAM UseDataKey ViaService widened": _sub(r'(?s)(sid\s*=\s*"UseDataKey".*?kms:ViaService"\s*values\s*=\s*)\["[^"]*"\]', r'\g<1>["*"]'),
    "key policy loses ViaService": _sub(r'(?s)(sid\s*=\s*"PipelineRoleUse".*?variable\s*=\s*")kms:ViaService"', r'\g<1>kms:Other"'),
    "plan wildcard resource": _sub(r"resources\s*=\s*\[aws_iam_openid_connect_provider\.github\.arn\]", 'resources = ["*"]'),
    "no TLS deny": _sub(r"aws:SecureTransport", "aws:Other"),
}


@pytest.mark.parametrize("name", list(MUTATIONS))
def test_guardrail_flags_widening(name):
    assert check(MUTATIONS[name](_read())), f"checker missed: {name}"


def test_checker_is_whitespace_insensitive():
    squashed = re.sub(r"[ \t]+", " ", _read())
    assert check(squashed) == []


def test_variable_validation_and_backend():
    v = (TF / "variables.tf").read_text(encoding="utf-8")
    assert "^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$" in v
    assert "^[a-z0-9][a-z0-9-]{1,22}[a-z0-9]$" in v
    b = _strip_comments((TF / "backend.tf").read_text(encoding="utf-8"))
    assert re.search(r"use_lockfile\s*=\s*true", b) and re.search(r"encrypt\s*=\s*true", b)
    assert not re.search(r"(?m)^\s*(bucket|key|region)\s*=", b)


def test_every_skip_has_a_reason():
    for n in ("main.tf", "iam.tf"):
        for line in (TF / n).read_text(encoding="utf-8").splitlines():
            if "checkov:skip" in line:
                assert re.search(r"checkov:skip=\w+:\S.{10,}", line), line
