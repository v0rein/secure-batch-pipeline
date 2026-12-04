"""Static guardrails for .github/workflows/*.yml (full gates: the workflow itself).

check() parses a workflow and returns a list of problems. Mutation tests alter a copy of the
committed ci.yml with each known weakening and assert check() flags it, so the guardrail is
proven able to fail.
"""
import os
import re
from pathlib import Path

import pytest

# Skip only on a host without PyYAML (set HOST_RUN=1); inside the image a missing module must fail.
if os.environ.get("HOST_RUN") == "1":
    pytest.importorskip("yaml", reason="workflow tests run inside the pipeline image")
import yaml  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"
CI = WF / "ci.yml"

USES = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}")
IMAGE_VAR = re.compile(r"\$\{?([A-Z]+_IMAGE)\}?")
PUSH_MAIN = ("github.event_name == 'push'", "github.ref == 'refs/heads/main'")
IDENTITY = '--certificate-identity "https://github.com/${{ github.repository }}/.github/workflows/ci.yml@refs/heads/main"'
ISSUER = "--certificate-oidc-issuer https://token.actions.githubusercontent.com"
WRITES_ALLOWED_IN = {"images"}          # the only job that may hold packages/id-token write
WRITE_SCOPES = {"packages", "id-token"}
BYPASS = re.compile(r"\|\|\s*(true|:|exit\s+0)\b|--soft-fail|--exit-code\s+0\b")

def _walk(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k, v
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)

def _segments(run):
    """Each `docker run ...` command, continuation lines joined."""
    flat = re.sub(r"\\\n\s*", " ", run)
    return re.findall(r"docker run[^\n]*", flat)

def check(text):
    """Return a list of guardrail violations in one workflow file's text."""
    bad = []
    doc = yaml.safe_load(text)
    on = doc.get("on", doc.get(True)) or {}
    jobs = doc.get("jobs") or {}

    # triggers
    for t in ("pull_request_target", "workflow_run"):
        if t in on:
            bad.append(f"forbidden trigger {t}")
    for t in ("push", "pull_request", "workflow_dispatch", "schedule"):
        if t not in on:
            bad.append(f"missing trigger {t}")

    # top-level permissions: empty mapping
    if doc.get("permissions") != {}:
        bad.append(f"top-level permissions must be {{}}, got {doc.get('permissions')!r}")

    # concurrency cancels PR runs only
    conc = doc.get("concurrency") or {}
    group = str(conc.get("group"))
    if conc.get("cancel-in-progress") is not True or "github.run_id" not in group or "pull_request" not in group:
        bad.append("concurrency: non-PR runs must get a unique group (run_id) so only PR runs are cancelled")

    # every uses: pinned to a 40-hex commit, with a version comment
    for k, v in _walk(doc):
        if k == "uses" and not USES.match(str(v)):
            bad.append(f"uses not pinned to a commit SHA: {v}")
    for line in text.splitlines():
        if re.match(r"\s*-?\s*uses:", line) and not re.search(r"#\s*v\d", line):
            bad.append(f"uses without '# vX.Y.Z' comment: {line.strip()}")

    # secrets: only GITHUB_TOKEN, never inside run text
    for m in re.finditer(r"secrets\.([A-Za-z0-9_]+)", text):
        if m.group(1) != "GITHUB_TOKEN":
            bad.append(f"secret other than GITHUB_TOKEN: {m.group(0)}")

    # no continue-on-error, no bypass idioms
    for k, v in _walk(doc):
        if k == "continue-on-error" and v not in (False, "false"):
            bad.append("continue-on-error set")
    # `if:` allow-list: a gate job or step runs unconditionally. Permitted: the push-to-main guard on the publish steps of
    # `images`, and `always()` on `ci-ok` only. Anything else (false, failure(), 1 == 2, always() on a gate) is flagged.
    for jn, job in jobs.items():
        cond = job.get("if")
        if cond is not None and not (jn == "ci-ok" and str(cond).strip() == "always()"):
            bad.append(f"{jn}: job-level if not allowed: {cond}")
        for s in job.get("steps", []):
            cond = s.get("if")
            publish = bool(re.search(r"docker push|docker login|cosign (sign|attest|verify)", s.get("run", ""))) \
                or str(s.get("uses", "")).startswith("sigstore/cosign-installer@")
            if cond is not None and not (jn == "images" and publish and str(cond).strip() == " && ".join(PUSH_MAIN)):
                bad.append(f"{jn}: step {s.get('name')!r} if not allowed: {cond}")
            run = s.get("run", "")
            if BYPASS.search(run):
                bad.append(f"{jn}: failure bypass in step {s.get('name')!r}")
            if "${{ secrets." in run:
                bad.append(f"{jn}: secret interpolated into run script")
            if re.search(r"\$\{\{\s*github\.(event|head_ref)", run):
                bad.append(f"{jn}: attacker-controlled context in run script ({s.get('name')!r})")
            if re.search(r":latest\b", run):
                bad.append(f"{jn}: latest tag used")

    # tool images: *_IMAGE env values carry a digest; docker run uses them or a digest literal
    env_imgs = {}
    for scope in [doc] + list(jobs.values()):
        for k, v in (scope.get("env") or {}).items():
            if k.endswith("_IMAGE"):
                env_imgs[k] = str(v)
                if not DIGEST.search(str(v)):
                    bad.append(f"{k} not pinned by digest")
    for jn, job in jobs.items():
        for s in job.get("steps", []):
            for seg in _segments(s.get("run", "")):
                var = IMAGE_VAR.search(seg)
                if var and var.group(1) not in env_imgs:
                    bad.append(f"{jn}: {var.group(1)} not defined in env")
                elif not var and not DIGEST.search(seg):
                    bad.append(f"{jn}: docker run image not pinned by digest: {seg[:70]}")
                # gate flags
                if "$TRIVY_IMAGE" in seg:
                    sub = re.search(r'"?\$TRIVY_IMAGE"?\s+(\w+)', seg)
                    sub = sub.group(1) if sub else ""
                    need = ["--exit-code 1", "--severity HIGH,CRITICAL"]
                    need += ["--ignore-unfixed"] if sub in ("fs", "image") else []
                    bad += [f"{jn}: trivy {sub} missing {n}" for n in need if n not in seg]
                    if not re.search(r"--ignorefile /?\.trivyignore\b", seg):
                        bad.append(f"{jn}: trivy {sub} without --ignorefile .trivyignore")
                if "$SEMGREP_IMAGE" in seg and "--error" not in seg:
                    bad.append(f"{jn}: semgrep without --error")
                if "$GITLEAKS_IMAGE" in seg and not ("--redact" in seg and "--exit-code 1" in seg):
                    bad.append(f"{jn}: gitleaks without --redact/--exit-code 1")
                if "$GITLEAKS_IMAGE" in seg:
                    # The scan's exit code is kept in $rc, so the step must end by re-raising it, and must reject a run that
                    # scanned no commits (gitleaks exits 0 after "0 commits scanned").
                    run = s.get("run", "")
                    if 'exit "$rc"' not in run:
                        bad.append(f"{jn}: gitleaks step does not re-raise the scan exit code")
                    if "[1-9][0-9]* commits scanned" not in run:
                        bad.append(f"{jn}: gitleaks step does not require at least one commit scanned")
                    # Without it gitleaks scans every fetched ref, so a secret on any other branch reds every run.
                    if "--log-opts=HEAD" not in seg:
                        bad.append(f"{jn}: gitleaks not scoped to the history under test (--log-opts=HEAD)")

    # jobs: own permissions + timeout; checkout hygiene; least privilege
    for jn, job in jobs.items():
        perms = job.get("permissions")
        if not isinstance(perms, dict):
            bad.append(f"{jn}: no job-level permissions")
            perms = {}
        if "timeout-minutes" not in job:
            bad.append(f"{jn}: no timeout-minutes")
        for scope, level in perms.items():
            if level == "write" and not (scope in WRITE_SCOPES and jn in WRITES_ALLOWED_IN):
                bad.append(f"{jn}: write permission {scope}")
        for s in job.get("steps", []):
            if str(s.get("uses", "")).startswith("actions/checkout@"):
                w = s.get("with") or {}
                if w.get("persist-credentials") is not False:
                    bad.append(f"{jn}: checkout without persist-credentials: false")
                if "fetch-depth" in w and not (jn == "gitleaks" and w["fetch-depth"] == 0):
                    bad.append(f"{jn}: fetch-depth outside gitleaks")
    gl = jobs.get("gitleaks", {})
    if not any((s.get("with") or {}).get("fetch-depth") == 0 for s in gl.get("steps", [])):
        bad.append("gitleaks job must checkout with fetch-depth: 0 (full history)")

    # push/login/sign only on push to main
    for jn, job in jobs.items():
        for s in job.get("steps", []):
            run = s.get("run", "")
            if re.search(r"docker push|cosign (sign|attest|verify)|docker login", run):
                cond = str(s.get("if", ""))
                if not all(g in cond for g in PUSH_MAIN):
                    bad.append(f"{jn}: step {s.get('name')!r} not guarded to push on main")

    # cosign: by digest, exact identity/issuer, verify steps last
    img = jobs.get("images", {}).get("steps", [])
    for s in img:
        run = s.get("run", "")
        if re.search(r"cosign (sign|attest|verify)", run):
            if '"$DIGEST_REF"' not in run or '"$REF"' in run:
                bad.append(f"cosign step {s.get('name')!r} must use \"$DIGEST_REF\" only")
    if "--certificate-identity-regexp" in text:
        bad.append("identity must be an exact match, not a regexp")
    verify = [s for s in img if re.search(r"cosign verify\s", s.get("run", ""))]
    verify_att = [s for s in img if "cosign verify-attestation" in s.get("run", "")]
    if not verify or not verify_att:
        bad.append("images job needs cosign verify and verify-attestation steps")
    for s in verify + verify_att:
        if IDENTITY not in s["run"] or ISSUER not in s["run"]:
            bad.append(f"{s.get('name')!r}: exact --certificate-identity/--certificate-oidc-issuer missing")
    if img and not (img[-1] in verify_att and verify and img.index(verify[0]) < len(img) - 1):
        bad.append("last step of images must be verify-attestation, after verify")
    for word in ("sign", "attest"):
        idx = [i for i, s in enumerate(img) if re.search(rf"cosign {word}\s", s.get("run", ""))]
        if not idx or (verify and idx[0] > img.index(verify[0])):
            bad.append(f"cosign {word} step missing or after verify")

    # publishing waits for every other gate job (a new gate that is not wired in fails here)
    gates = set(jobs) - {"images", "ci-ok"}
    if "images" in jobs and set(jobs["images"].get("needs") or []) != gates:
        bad.append(f"images.needs must be exactly every other gate: missing {sorted(gates - set(jobs['images'].get('needs') or []))}")

    # aggregate
    ok = jobs.get("ci-ok")
    if not ok:
        bad.append("no ci-ok aggregate job")
    else:
        if set(ok.get("needs") or []) != set(jobs) - {"ci-ok"}:
            bad.append("ci-ok must need every other job")
        if "always()" not in str(ok.get("if")):
            bad.append("ci-ok must run if: always()")
    return bad

def _read():
    return CI.read_text(encoding="utf-8")

def test_workflow_is_named_ci_yml():
    # Terraform's write-role trust pins job_workflow_ref to .github/workflows/ci.yml.
    assert CI.is_file()
    assert sorted(p.name for p in WF.glob("*.y*ml")) == ["ci.yml"]

def test_committed_workflow_passes_guardrails():
    assert check(_read()) == []

def test_every_workflow_file_is_checked():
    for p in WF.glob("*.y*ml"):
        assert check(p.read_text(encoding="utf-8")) == [], p.name

TOOLS = ROOT / ".github" / "tools" / "Dockerfile"

def _tool_pins():
    """alias -> ref from `FROM ref AS alias` lines of the Dependabot pin manifest."""
    return dict((a, r) for r, a in re.findall(r"(?m)^FROM (\S+) AS (\w+)$", TOOLS.read_text(encoding="utf-8")))

def test_tool_pins_agree_everywhere():
    # Dependabot bumps .github/tools/Dockerfile; ci.yml env and scripts/tfcheck.sh must carry the very same refs.
    pins = _tool_pins()
    assert set(pins) == {"gitleaks", "semgrep", "trivy", "checkov", "syft", "actionlint", "terraform"}
    env = dict(re.findall(r"(?m)^  ([A-Z]+)_IMAGE: (\S+)$", _read()))
    for name in ("gitleaks", "semgrep", "trivy", "checkov", "syft", "actionlint"):
        assert env[name.upper()] == pins[name], name
    assert set(env) == {n.upper() for n in pins} - {"TERRAFORM"}
    sh = (ROOT / "scripts" / "tfcheck.sh").read_text(encoding="utf-8")
    assert re.search(r"(?m)^TF=(\S+)$", sh).group(1) == pins["terraform"]
    assert re.search(r"(?m)^CK=(\S+)$", sh).group(1) == pins["checkov"]
    assert pins["actionlint"] in (ROOT / "Makefile").read_text(encoding="utf-8")

def test_base_image_pins_are_literal_and_agree():
    # Dependabot's docker updater only rewrites literal FROM refs; the two pipeline stages must stay identical.
    pipe = re.findall(r"(?m)^FROM (apache/airflow:\S+) AS (?:jars|base)$", (ROOT / "docker/pipeline/Dockerfile").read_text(encoding="utf-8"))
    assert len(pipe) == 2 and pipe[0] == pipe[1] and "@sha256:" in pipe[0]
    dash = re.findall(r"(?m)^FROM (python:\S+) AS base$", (ROOT / "docker/dashboard/Dockerfile").read_text(encoding="utf-8"))
    assert len(dash) == 1 and "@sha256:" in dash[0]
    for f in ("pipeline", "dashboard"):
        assert not re.search(r"(?m)^(ARG \w+_IMAGE|FROM \$)", (ROOT / "docker" / f / "Dockerfile").read_text(encoding="utf-8")), f

def test_upstream_images_are_found_in_compose():
    # ci.yml greps digest-pinned image refs out of docker-compose.yml; the grep must still find both.
    pat = re.search(r"grep -oE '([^']+)' docker-compose\.yml", _read()).group(1)
    assert "(" not in pat      # no capture groups: findall must return whole refs
    refs = set(re.findall(pat, (ROOT / "docker-compose.yml").read_text(encoding="utf-8")))
    assert any(r.startswith("chrislusf/seaweedfs:") for r in refs)
    assert any(r.startswith("postgres:") for r in refs)

def _sub(pattern, repl, count=1):
    def mut(src):
        out, n = re.subn(pattern, repl, src, count=count)
        assert n >= 1, f"mutation did not apply: {pattern}"
        return out
    return mut

def _drop_on_trivy_line(n, flag):
    """Remove `flag` (and its argument, for --ignorefile) from the n-th line that runs $TRIVY_IMAGE."""
    def mut(src):
        lines = src.split("\n")
        idx = [i for i, l in enumerate(lines) if "$TRIVY_IMAGE" in l and "docker run" in l]
        assert len(idx) == 4, idx
        i = idx[n]
        pat = r" --ignorefile \S+" if flag == "--ignorefile" else " " + re.escape(flag)
        new, c = re.subn(pat, "", lines[i], count=1)
        assert c == 1, (n, flag, lines[i])
        lines[i] = new
        return "\n".join(lines)
    return mut

MUTATIONS = {
    "action unpinned": _sub(r"(actions/checkout@)[0-9a-f]{40}", r"\g<1>v7.0.1"),
    "action pin without version comment": _sub(r"(actions/checkout@[0-9a-f]{40}) +# v[\d.]+", r"\1"),
    "top-level permissions widened": _sub(r"(?m)^permissions: \{\}\n", "permissions: read-all\n"),
    "top-level permissions removed": _sub(r"(?m)^permissions: \{\}\n", ""),
    "job permissions dropped": _sub(r"(?m)^    permissions:\n      contents: read\n", ""),
    "job timeout dropped": _sub(r"(?m)^    timeout-minutes: \d+\n", ""),
    "contents write": _sub(r"(?m)^      contents: read\n", "      contents: write\n"),
    "pull_request_target": _sub(r"(?m)^  pull_request:\n", "  pull_request_target:\n"),
    "workflow_run": _sub(r"(?m)^  workflow_dispatch:\n", "  workflow_run:\n    workflows: [x]\n    types: [completed]\n"),
    "schedule removed": _sub(r"(?m)^  schedule:\n    - cron: .*\n", ""),
    "|| true": _sub(r"(python3 scripts/check_trivyignore\.py \.trivyignore)", r"\1 || true"),
    "continue-on-error": _sub(r"(?m)^(    timeout-minutes: \d+\n)", r"\1    continue-on-error: true\n"),
    "persist-credentials true": _sub(r"persist-credentials: false", "persist-credentials: true"),
    "fetch-depth outside gitleaks": _sub(r"(?s)(  semgrep:.*?persist-credentials: false)", r"\1\n          fetch-depth: 0"),
    "event context in run": _sub(r"python3 scripts/check_trivyignore\.py", 'echo "${{ github.event.pull_request.title }}"; python3 scripts/check_trivyignore.py'),
    "head_ref in run": _sub(r"python3 scripts/check_trivyignore\.py", 'echo "${{ github.head_ref }}"; python3 scripts/check_trivyignore.py'),
    "other secret": _sub(r"secrets\.GITHUB_TOKEN", "secrets.MY_PAT"),
    "secret in run": _sub(r"python3 scripts/check_trivyignore\.py", 'echo "${{ secrets.GITHUB_TOKEN }}"; python3 scripts/check_trivyignore.py'),
    "push unguarded": _sub(r"(?m)^\s+if: github\.event_name == 'push' && github\.ref == 'refs/heads/main'\n", ""),
    "sign unguarded for PRs": _sub(r"(?m)^(\s+if: )github\.event_name == 'push' && github\.ref == 'refs/heads/main'\n", r"\1github.event_name == 'push'\n"),
    "identity as regexp": _sub(r"--certificate-identity ", "--certificate-identity-regexp ", count=0),
    "issuer dropped": _sub(r"--certificate-oidc-issuer https://token\.actions\.githubusercontent\.com", "", count=0),
    "verify by tag": _sub(r'"\$DIGEST_REF"', '"$REF"', count=0),
    "verify-attestation removed": _sub(r"verify-attestation", "verify", count=0),
    "latest tag": _sub(r'-t "\$REF"', '-t "$REF" -t "$NAME:latest"'),
    "tool image unpinned": _sub(r"(TRIVY_IMAGE: [^@\n]+)@sha256:[0-9a-f]{64}", r"\1"),
    "docker run with floating image": _sub(r'"\$SEMGREP_IMAGE"', "semgrep/semgrep:latest"),
    "semgrep without --error": _sub(r" --error", ""),
    "trivy without --ignore-unfixed": _sub(r" --ignore-unfixed", ""),
    "trivy exit code 0 (fs)": _sub(r"(fs --no-progress[^\n]*?)--exit-code 1", r"\g<1>--exit-code 0"),
    "trivy exit code 0 (config)": _sub(r"( config )--exit-code 1", r"\g<1>--exit-code 0"),
    "trivy exit code 0 (upstream image)": _sub(r'(--ignorefile /\.trivyignore "\$ref")', r'--exit-code 0 \g<1>'),
    "trivy exit code 0 (built image)": _sub(r'(--ignorefile /\.trivyignore "\$REF")', r'--exit-code 0 \g<1>'),
    "images does not wait for a gate": _sub(r"(needs: \[gitleaks, semgrep, trivy-fs, trivy-config, checkov, terraform, actionlint, )tests, ", r"\g<1>"),
    "images has no needs": _sub(r"(?m)^    needs: \[gitleaks.*\]\n(?=    runs-on: ubuntu-24.04\n    timeout-minutes: 45)", ""),
    "gate step disabled": _sub(r"(      - name: Semgrep, fail on any finding\n)", r"\g<1>        if: false\n"),
    "gate step disabled (expr)": _sub(r"(      - name: Semgrep, fail on any finding\n)", r"\g<1>        if: ${{ false }}\n"),
    "gate step if failure()": _sub(r"(      - name: Semgrep, fail on any finding\n)", r"\g<1>        if: failure()\n"),
    "gate step if 1 == 2": _sub(r"(      - name: Semgrep, fail on any finding\n)", r"\g<1>        if: ${{ 1 == 2 }}\n"),
    "gate step if always()": _sub(r"(      - name: Semgrep, fail on any finding\n)", r"\g<1>        if: always()\n"),
    "gate job if failure()": _sub(r"(  semgrep:\n    name: semgrep \(SAST\)\n)", r"\g<1>    if: failure()\n"),
    "images job if always()": _sub(r"(  images:\n    name: [^\n]*\n)", r"\g<1>    if: always()\n"),
    "images build step if always()": _sub(r"(      - name: Build runtime target[^\n]*\n)", r"\g<1>        if: always()\n"),
    "images scan step if always()": _sub(r"(      - name: Trivy image scan[^\n]*\n)", r"\g<1>        if: always()\n"),
    "images push guard weakened to always()": _sub(r"(?m)^(      - name: Push, record the registry digest\n\s+if: ).*$", r"\g<1>always()"),
    "push-main guard on the trivy image scan": _sub(r"(      - name: Trivy image scan[^\n]*\n)", r"\g<1>        if: github.event_name == 'push' && github.ref == 'refs/heads/main'\n"),
    "push-main guard on the SBOM step": _sub(r"(      - name: SBOM \(CycloneDX\)\n)", r"\g<1>        if: github.event_name == 'push' && github.ref == 'refs/heads/main'\n"),
    "push-main guard on the image build": _sub(r"(      - name: Build runtime target[^\n]*\n)", r"\g<1>        if: github.event_name == 'push' && github.ref == 'refs/heads/main'\n"),
    "gitleaks without --exit-code 1": _sub(r"(git --redact --no-banner) --exit-code 1", r"\g<1>"),
    "gitleaks exit code not re-raised": _sub(r'(?m)^          exit "\$rc"\n', ""),
    "gitleaks zero-commit guard removed": _sub(r"(?m)^          grep -Eq '\[1-9\].*\n", ""),
    "gitleaks scans every fetched ref": _sub(r"(--exit-code 1) --log-opts=HEAD", r"\g<1>"),
    **{
        f"trivy {label} without {flag}": _drop_on_trivy_line(n, flag)
        for n, label in enumerate(("fs", "config", "upstream image", "built image"))
        for flag in ("--severity HIGH,CRITICAL", "--ignorefile")
    },
    "trivy fs with a different ignore file": _sub(r"--ignorefile \.trivyignore \.", "--ignorefile other.ignore ."),
    "ci-ok if weakened": _sub(r"(?m)^    if: always\(\)$", "    if: always() && false"),
    "gate job disabled": _sub(r"(  semgrep:\n    name: semgrep \(SAST\)\n)", r"\g<1>    if: false\n"),
    "gitleaks without --redact": _sub(r" --redact", ""),
    "ci-ok misses a job": _sub(r"(needs: \[[^\]]*)semgrep, ", r"\1"),
    "ci-ok not always": _sub(r"(?m)^    if: always\(\)$", "    if: success()"),
    "concurrency cancels main": _sub(r"group: ci-.*", "group: ci-${{ github.ref }}"),
}

@pytest.mark.parametrize("name", list(MUTATIONS))
def test_guardrail_flags_weakening(name):
    assert check(MUTATIONS[name](_read())), f"checker missed: {name}"

def test_no_gate_is_piped():
    # Default `run:` shell is `bash -e` without pipefail: `docker run ... | tee` would swallow the gate's exit code.
    for name, job in yaml.safe_load(_read())["jobs"].items():
        for s in job.get("steps", []):
            for seg in _segments(s.get("run", "")):
                assert "|" not in seg.replace("||", ""), f"{name}: piped docker run: {seg[:80]}"

def test_dependabot_covers_every_ecosystem_weekly():
    d = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    assert d["version"] == 2
    got = {(u["package-ecosystem"], u["directory"]) for u in d["updates"]}
    assert got >= {("pip", "/"), ("docker", "/docker/pipeline"), ("docker", "/docker/dashboard"), ("docker", "/.github/tools"),
                   ("docker-compose", "/"), ("github-actions", "/"), ("terraform", "/terraform")}
    assert all(u["schedule"]["interval"] == "weekly" for u in d["updates"])
    # every directory it points at must exist
    assert all((ROOT / u["directory"].lstrip("/")).is_dir() for u in d["updates"])


def test_dependabot_has_a_cooldown_on_every_update():
    # Semgrep (dependabot-missing-cooldown) fails the build otherwise; a fresh release is not adopted for 7 days.
    d = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    assert all(u.get("cooldown", {}).get("default-days", 0) >= 7 for u in d["updates"])
