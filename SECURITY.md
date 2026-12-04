# Security policy

This is a portfolio project, not a supported product. There is no SLA and no bounty.

Status: `.github/workflows/ci.yml` runs on GitHub and is green on `main` ([first green run](https://github.com/v0rein/secure-batch-pipeline/actions/runs/47263038866), 2026-12-04). That run pushed both images to GHCR, signed them keyless with Cosign, attested the CycloneDX SBOMs and verified both in the same job. The signature was also verified from a laptop, and a wrong `--certificate-identity` is rejected.

## Verify an image

Images are tagged `sha-<full commit SHA>` under `ghcr.io/v0rein/secure-batch-pipeline/{pipeline,dashboard}`. Verify by digest, not by tag:

```sh
ref=ghcr.io/v0rein/secure-batch-pipeline/pipeline@sha256:7321676912e31e888c4d983379fb3efa78b0937c05f1c3de4999ce2e8c0d3aa2
id=https://github.com/v0rein/secure-batch-pipeline/.github/workflows/ci.yml@refs/heads/main
iss=https://token.actions.githubusercontent.com
cosign verify "$ref" --certificate-identity "$id" --certificate-oidc-issuer "$iss"
cosign verify-attestation --type cyclonedx "$ref" --certificate-identity "$id" --certificate-oidc-issuer "$iss"
```

Both exit 0 with cosign v3.0.4. Only `ci.yml` on `main` of this repository can produce a signature that passes, so an image built anywhere else, or by a workflow on another branch, fails the check.

## Reporting a vulnerability in this repository

Use GitHub's private "Report a vulnerability" (security advisories) on the repository's Security tab . Please do not open a public issue for a vulnerability. There is no email address for reports.

## The gates

`ci.yml` runs on push to `main`, pull requests, manual dispatch and a weekly schedule (Mondays 06:17 UTC, because vulnerability databases change without a commit). Every job is a gate; the aggregate job `ci-ok` fails if any job result is not `success` and is the one status check branch protection should require. All tools run as containers pinned by tag and digest. Trivy HIGH/CRITICAL means severity `HIGH,CRITICAL`; suppressions come only from `.trivyignore`.

| Job | Tool | What it checks | What fails the build |
|---|---|---|---|
| `gitleaks` | gitleaks v8.30.1 | Secrets in every commit (`fetch-depth: 0`, `git` mode). Scope is every ref the checkout fetched, not just the branch under test, so a secret on any branch turns this gate red (visible on the `gate-proof/*` pull requests) | `--exit-code 1` on any finding (`--redact` keeps values out of the log). The step also fails if the output does not report at least one commit scanned (gitleaks exits 0 after scanning nothing when git cannot read the repo) |
| `semgrep` | Semgrep 1.186.0 | SAST with registry rulesets `p/python`, `p/dockerfile`, `p/github-actions`, `p/secrets`, `p/owasp-top-ten`, `p/terraform`; metrics off | `--error`: any finding |
| `trivy-fs` | Trivy 0.76.2 `fs` | Python dependencies in `requirements*.txt` (`--file-patterns 'pip:requirements.*\.txt'`, `--scanners vuln`) | `--exit-code 1 --severity HIGH,CRITICAL --ignore-unfixed --ignorefile .trivyignore` |
| `trivy-config` | Trivy `config` | Misconfiguration in Dockerfiles and Terraform | `--exit-code 1 --severity HIGH,CRITICAL --ignorefile .trivyignore` (no `--ignore-unfixed`: it does not apply to misconfigurations) |
| `checkov` | Checkov 3.4.5 | `--framework dockerfile github_actions` | Any failed check. The step also fails if the output has no `dockerfile scan results` or no `github_actions scan results` section, because Checkov exited 0 without scanning a workflow it could not read |
| `terraform` | `scripts/tfcheck.sh`: Terraform 1.17.2 and Checkov 3.4.5, pinned images | `fmt -check -recursive`, `init -backend=false`, `validate`, Checkov `--framework terraform` | Any non-zero step. Last local run: Checkov 125 passed, 0 failed, 12 skipped (inline skips in `terraform/main.tf`, each with a reason) |
| `actionlint` | actionlint 1.7.12 | Workflow syntax and, through shellcheck, the `run:` blocks | Any finding |
| `tests` | `make test` | Unit tests inside the pipeline test image (includes the dbt fixture build) and the dashboard image's `test` stage, where pytest runs during the build | Any failing test; in the dashboard stage also any skipped test (the pipeline image only prints skips, `-rs`) |
| `trivyignore` | `scripts/check_trivyignore.py` | Every `.trivyignore` entry has a reason and an expiry | Missing reason, malformed date, expired entry, or expiry more than 90 days ahead |
| `upstream-images` | Trivy `image` | The digest-pinned SeaweedFS and Postgres refs read from `docker-compose.yml` (fails if fewer than two refs are found) | `--exit-code 1 --severity HIGH,CRITICAL --ignore-unfixed --ignorefile` |
| `images` (matrix `pipeline`, `dashboard`) | Docker, Trivy, Syft v1.57.2, Cosign | Builds the `runtime` target; Trivy `image` scan; CycloneDX SBOM (fails if empty); on push to `main` only: push to GHCR, Cosign keyless sign, SBOM attestation, verify of both | Needs every other gate job (`needs`), so nothing is built-and-published for a commit that fails one. Trivy `image` with `--exit-code 1 --severity HIGH,CRITICAL --ignore-unfixed --ignorefile`. Any Cosign step failing, including its own verify |
| `ci-ok` | Python in a shell step | Reads `needs` results of all other jobs; `if: always()` | Any job that is not `success` (failed, cancelled or skipped) |

Notes on coverage:

- Checkov and Trivy have no `docker-compose.yml` scanner for the hardening settings. Compose hardening is enforced by unit tests that run in `tests`: `tests/unit/test_compose_hardening.py` checks every service for `cap_drop: [ALL]`, `read_only: true`, `no-new-privileges:true` and loopback-only published ports, allows `cap_add` only on the SeaweedFS service (`CHOWN`, `SETUID`, `SETGID`), and has mutation tests proving each rule can fail; `tests/unit/test_compose_memory.py` checks the memory limits (equal memory and swap limits, total under the VM size) for the long-running services only, not the one-shot init jobs' peaks or the test-profile service; `test_exception_premises.py` checks the Postgres user.
- `--ignore-unfixed` applies to `trivy-fs`, `upstream-images` and the image scan: a vulnerability with no fixed release does not fail the build. It does not apply to `trivy config`.
- `tests/unit/test_workflows.py` checks `ci.yml` itself: SHA-pinned actions, empty top-level permissions, no `pull_request_target`, `--exit-code 1`, `--severity HIGH,CRITICAL`, `--ignore-unfixed` (fs and image scans) and `--ignorefile .trivyignore` on every Trivy command, `--error` on Semgrep, `--redact` and `--exit-code 1` on gitleaks plus its re-raised exit code and zero-commit guard, publish steps guarded to push on `main`, an allow-list for `if:` conditions, the exact Cosign identity. Each of these has at least one mutation test that weakens a copy of `ci.yml` and must be flagged; the test file lists them, and anything it does not list is not checked. `tests/unit/test_terraform_static.py` does the same for the IAM code.

## Pipeline and container hardening

CI workflow:

- Actions are pinned to full commit SHAs with a version comment. Dependabot proposes bumps; it opened its first seven pull requests on publication.
- `permissions: {}` at the top; each job lists what it needs (`contents: read`). `packages: write` and `id-token: write` exist only on `images`, and every step that uses them is guarded by `github.event_name == 'push' && github.ref == 'refs/heads/main'`.
- No `pull_request_target` and no `workflow_run` trigger. Checkout uses `persist-credentials: false`. The only secret used is `GITHUB_TOKEN`, passed through `env`, never interpolated into a script.
- The concurrency group cancels superseded pull request runs only; runs on `main` and scheduled runs get their own group.

Containers (`docker-compose.yml`):

- `cap_drop: [ALL]`, `no-new-privileges`, read-only root filesystem on every service. SeaweedFS adds back `CHOWN`, `SETUID`, `SETGID` (its entrypoint starts as root, chowns `/data`, then drops to uid 1000). Postgres runs as uid 70 with no added capabilities. No other service adds capabilities.
- Per-container memory limits with swap disabled (checked for the long-running services by `test_compose_memory.py`); published ports bind to `127.0.0.1` (checked for every service by `test_compose_hardening.py`).
- No package, jar or extension is downloaded at run time (only the GH Archive input download in `ingest` needs the network): the hadoop-aws, AWS SDK and `jars.txt` jars are checksum-verified at build time, pyspark's own jars come from pip, and the DuckDB `httpfs` extension is installed at build time. Base images are pinned by digest. The pipeline image runs as the `airflow` user; `pip` is removed from the runtime stage.
- S3 emulator: SeaweedFS (not MinIO, which has no pullable official image); see [ADR 0001](docs/adr/0001-s3-emulator-image.md).

## Vulnerability exceptions (`.trivyignore`)

Format, one per line: `CVE-XXXX-YYYY  # reason; expires=YYYY-MM-DD`.

- A reason is required. By convention it names the condition the advisory needs and why this batch job does not meet it (or says what was not checked); only review enforces that. The script checks just that the reason is non-empty.
- Expiry is at most 90 days ahead. `check_trivyignore.py` fails the `trivyignore` job on a missing reason, a malformed or past date, or a date beyond 90 days. `expires == today` is still valid.
- All 67 current entries expire on **2027-02-16**. The `trivyignore` job turns red from 2027-02-17 (and `ci-ok` with it; `images` is then skipped because it needs every gate) unless they are renewed or removed. The unit test that checks the committed file does not use the real date, so `make test` and the `tests` job stay green; the `trivyignore` job is the only expiry gate.
- Renewing means editing the date. The control is therefore review, not cryptography: nothing stops a reviewer from approving a bumped date without re-checking. The reasons and the 90-day cap make a silent renewal visible in the diff, nothing more.
- IDs apply globally to every scan that reads the file, not per package or image. An ID listed for one library also hides the same advisory in another.

Current entries (all have a fixed release that this repo cannot take yet, except where stated):

| Group | Count | Why it is listed |
|---|---|---|
| netty inside `aws-java-sdk-bundle` 1.12.797 | 12 | Relocated private copy of netty; 1.12.797 is the newest 1.12 release and S3A uses the Apache HTTP client, not the SDK's netty async path, so the vulnerable codecs are not on the request path (CVE-2026-42584 and CVE-2026-42587 would become reachable if S3A were switched to the netty client) |
| Hadoop 3.3.4 `hadoop-client-runtime` and `parquet-jackson` (shaded libraries: protobuf, jackson, avro, json-smart, jetty, jline, kerby and others) | 26 | Spark 3.5.9 pins Hadoop 3.3.4; each entry gives the advisory's precondition and why this job does not meet it, or says what was not verified (for the jackson entries, whether the shaded copies use the affected parser or mapper was not checked inside the jars); that is an argument about this job, not a fix |
| Spark 3.5.9 own jars (aircompressor, jetty-security, guava) | 3 | The fix is in Spark 4.x; the reasons depend on local mode, parquet-only input written by the same job, and `spark.ui.enabled` being `false` (a unit test pins it) |
| `gosu` binary in the upstream Postgres image (Go standard library) | 26 | The binary is present but never run because compose starts the container as uid 70 and the entrypoint calls `gosu` only as root (a unit test pins `user: "70:70"` and no `cap_add`); the fix needs an upstream rebuild |

The 67 entries are the IDs; the scanners report more findings than IDs because one advisory can hit several jars.

Upgrade plan. The real fix is Spark 4.x with Hadoop 3.4.x. It needs Java 17 or newer (the image already uses 17) and changes to S3A configuration and the AWS SDK (v2) and is not done. I checked one shortcut: replacing `hadoop-client-runtime` 3.3.4 with 3.3.6 inside the Spark 3.5.9 image. I scanned the two jars with the pinned Trivy (`rootfs`, HIGH/CRITICAL, `--ignore-unfixed`, today's database): 3.3.4 has 27 distinct advisory IDs, 3.3.6 has 25. Only two are cleared (CVE-2022-42003 and CVE-2022-42004, jackson-databind 2.12.7 becomes 2.12.7.1), and 3.3.6 still carries the other 25, including the protobuf, avro, json-smart and jline ones. That is a static scan; I did not run Spark with the swapped jar, and Spark 3.5.9 is built and tested against Hadoop 3.3.4. A `hadoop-aws` swap was not evaluated. It is not worth an unsupported combination for two entries. Reconciling the counts: the 26 entries in the Hadoop group cover both `hadoop-client-runtime` and `parquet-jackson` (whose 7 advisories are jackson IDs that also occur in the Hadoop jar, so they add no new IDs); the 27 and 25 above are Trivy's IDs for `hadoop-client-runtime` alone, which also include `CVE-2026-102554` (guava), counted in the Spark group here.

## Triage

When a gate reports a finding or an exception comes up for renewal, prioritise by:

1. CVSS severity of the advisory, and whether the vulnerable code path is reachable in this job (local-mode Spark, no inbound network service, input is public GH Archive data).
2. EPSS (probability of exploitation in the next 30 days) as a tie-breaker.
3. CISA KEV: a listed vulnerability is exploited in the wild and goes first regardless of the rest.

This is done by hand. Automated EPSS or reachability analysis is out of scope for v1; the gates fail on severity and fix availability only.

## Supply chain: how a reviewer verifies an image

Images are tagged `ghcr.io/<owner>/<repo>/pipeline:sha-<commit>` and `.../dashboard:sha-<commit>`, then signed and attested **by digest**. `<owner>`, `<repo>` and `<digest>` below are placeholders.

```bash
IMAGE=ghcr.io/<owner>/<repo>/pipeline@sha256:<digest>
IDENTITY=https://github.com/<owner>/<repo>/.github/workflows/ci.yml@refs/heads/main
ISSUER=https://token.actions.githubusercontent.com

cosign verify "$IMAGE" \
  --certificate-identity "$IDENTITY" --certificate-oidc-issuer "$ISSUER"

cosign verify-attestation --type cyclonedx "$IMAGE" \
  --certificate-identity "$IDENTITY" --certificate-oidc-issuer "$ISSUER"
```

Use the repository's `<owner>/<repo>` with the same casing as GitHub for the identity (it is matched exactly) and lowercase for the image path (GHCR requires it). The identity is an exact match (not a regexp) and names the workflow file and `main`. The CycloneDX SBOM is also uploaded as a workflow artifact (`sbom-pipeline`, `sbom-dashboard`). **These commands have not been run against a published image.** The same two commands run as the last steps of the `images` job, so the first push to `main` is the first test of the whole path.

## Known limitations

- No DAST, no runtime monitoring or detection, and no policy engine (OPA or Kyverno) in v1.
- Image builds are not reproducible: the Dockerfiles run `apt-get upgrade` to take Debian security fixes newer than the pinned base digest (the Trivy gate requires them). Trade-off: fresh OS patches over reproducibility. Digests pin only the base image. The JRE is also pinned to an exact Debian package version (`JRE_VERSION` in `docker/pipeline/Dockerfile`), which Debian removes when it supersedes it: the pipeline image build then fails until the pin is bumped.
- Trivy's vulnerability database is downloaded at run time, so the same commit can pass today and fail next week. That is intended (the weekly schedule), but it means a green run is not a permanent statement.
- `.trivyignore` IDs apply globally (see above).
- Dependabot cannot rewrite the tool-image pins inside `ci.yml` (it does not read workflow `env`) nor `scripts/tfcheck.sh` and the `Makefile`. The pins are mirrored in `.github/tools/Dockerfile`, which Dependabot does read, and `test_tool_pins_agree_everywhere` fails when they differ. So a Dependabot bump of `.github/tools/Dockerfile` makes the `tests` job fail until the same PR also updates the refs in `ci.yml`, `scripts/tfcheck.sh` and the actionlint line in the `Makefile`. Not covered by Dependabot at all: the jars in `docker/pipeline/jars.txt`, the Airflow constraints file and the Cosign release installed by the installer action.
- SeaweedFS filer (8888) and master (9333) answered without credentials to another container on the compose network. Checked on 2026-11-18 by starting the `minio` service and requesting them from a second container: the filer returned 200 with its HTML page, the master returned 200 with cluster and topology JSON, the volume server returned 404 on `/status` (nothing more was probed), and the S3 port (8333) returned 403 `AccessDenied` to an anonymous request. I did not test writes through the filer. The filer is the file layer under the S3 gateway, so it probably exposes the same data without the S3 key (not tested). None of these ports is published on the host (the host could not connect to 8888 or 9333); only 8333 is, on `127.0.0.1`.
- Default credentials: `.env.example` ships fixed public dev values (`devs3user` / `devs3-password` and a fixed Postgres password). The Makefile `.env` rule (and the PowerShell snippet in the README) replaces the S3 key pair and the Postgres password with random per-clone values, together with the four Airflow secrets, so a `.env` made this way has none of the fixed values. A `.env` copied by hand from `.env.example`, or one created before this change, keeps them; change them before exposing any port beyond loopback.
- The dashboard has no authentication; it is published on loopback only. Airflow uses the single admin user and password from `.env`.
- CI: the Trivy image scan and Syft mount `/var/run/docker.sock` into their containers, which is root-equivalent on the runner for the length of that step (the runner is discarded afterwards). The `images` job holds `packages: write` and `id-token: write` on pull request runs too; the steps that use them are guarded to push on `main`, and GitHub documents that pull requests from forks get a read-only token (not observed here), but the permission is declared for the whole job.
- The Terraform plan role is a best-effort read-only starting point, not verified least privilege; it can read the state object. Branch protection on `main` is an assumption of the write role's trust. See [terraform/README.md](terraform/README.md).
- Terraform has never been applied (Phase 2, no AWS account yet). The pipeline has not been run against real S3.
