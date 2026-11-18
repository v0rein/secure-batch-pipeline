# Terraform

> **PENDING AWS ACCOUNT (Phase 2): none of this has been applied.**
> Written and statically checked only (`fmt`, `validate`, Checkov). No plan has ever run against AWS.

Creates: three S3 buckets (`raw`, `curated`, `quarantine`; the pipeline also writes a quarantine location), one KMS key
(rotation on, alias `alias/<name_prefix>-data`), the GitHub OIDC provider and two roles: a narrowly scoped write role and a best-effort read-only plan role.
Bucket names: `<name_prefix>-<account-id>-<raw|curated|quarantine>` (account id from `aws_caller_identity`, resolved at plan time only).

Controls on every bucket: versioning, SSE-KMS with bucket key, all four public-access blocks, lifecycle (abort multipart after 7 days, noncurrent versions expire after 30 days; current objects are never expired).

Two roles, split so that a pull request can never write:

- **Write role** `<name_prefix>-pipeline` (pipeline and smoke test): trust is `StringEquals` on audience `sts.amazonaws.com`, `sub` = `repo:<github_repo>:ref:refs/heads/main` only, and `job_workflow_ref` = `<github_repo>/.github/workflows/<workflow_file>@refs/heads/main` (variable `workflow_file`, default `ci.yml`). `pull_request` is not trusted: a PR workflow file comes from the PR branch, so anyone with repo write access could edit it and get Put/Delete on the buckets, bypassing review. Never use `pull_request_target` with a checkout of fork code (its `sub` is the main ref, which this role trusts). Policy: S3 list/get/put/delete on the three buckets, `kms:Decrypt/GenerateDataKey/DescribeKey` on the one key. No IAM, EC2 or account-wide rights. The key use is limited to calls made through S3 in the configured region (`kms:ViaService = s3.<region>.amazonaws.com`) from this account (`kms:CallerAccount`). These conditions are on the role's IAM statement `UseDataKey`, which is what limits it: the key policy's root `kms:*` statement delegates to IAM, so an IAM grant without conditions would work regardless of the conditions on the key-policy statement `PipelineRoleUse`. Both statements carry them, and `tests/unit/test_terraform_static.py` asserts both (and fails if either loses them).

**Assumption:** the write role's trust (`sub` = `main`, pinned `job_workflow_ref`) is only as strong as the protection of `main`. Branch protection with required reviews (and `ci-ok` as the required check) on `main` is assumed and is a GitHub repository setting, not something this Terraform creates or checks.
- **Plan role** `<name_prefix>-plan` (CI `terraform plan` on pull requests): trust is `StringEquals` on audience and `sub` = `repo:<github_repo>:pull_request`. Read-only: S3 bucket-configuration `Get*` on the three buckets, `GetObject` on the state key only (variables `state_bucket`, `state_key`), `kms:DescribeKey/GetKeyRotationStatus/GetKeyPolicy/ListResourceTags` on the key, `iam:Get*/List*` on the two roles and the OIDC provider. No Put/Delete, no `kms:Decrypt/GenerateDataKey`. It can read the state object, which holds resource attributes: treat that as readable by any pull request in the repository (trust `pull_request`, including from branches of anyone with write access). **This policy is a best-effort read-only starting point, not a verified least-privilege one:** exact refresh permissions cannot be verified offline, so tighten or extend it after the first real plan.

The plan role cannot use the S3 lock file (`use_lockfile = true` in `backend.tf` writes `<state_key>.tflock`, and the role has no Put/Delete). A CI plan must run with `-lock=false`, or the role needs a grant scoped to the `*.tflock` object only (which makes it a writer to that one key). Not decided yet.

Output names are `pipeline_role_arn` and `plan_role_arn`. The original plan in `docs/plans/` calls the output `role_arn`; that is historical and left as written.

Optional hardening, not implemented: gate the write role behind a GitHub Environment with required reviewers and change its `sub` to `repo:<github_repo>:environment:<name>`. A `repository_id` condition (the numeric id, `token.actions.githubusercontent.com:repository_id`) survives repo renames and owner takeovers.

Gotchas:

- An account holds one OIDC provider per URL. If the GitHub provider already exists, apply fails with `EntityAlreadyExists`; import it first:
  `terraform import aws_iam_openid_connect_provider.github arn:aws:iam::<account-id>:oidc-provider/token.actions.githubusercontent.com`
- `sub` matching is case-sensitive: `github_repo` must match GitHub's casing exactly.
- Buckets also get ownership `BucketOwnerEnforced` (ACLs off) and a policy denying `aws:SecureTransport=false`.

## Local checks (no AWS credentials)

```bash
bash scripts/tfcheck.sh   # fmt -check, init -backend=false, validate, Checkov (pinned Docker images); exits non-zero on any failure
```

Checkov suppressions are inline in `main.tf`, each with a reason (KMS key-policy `*` is self-referential; no access logging, replication or notifications for a no-compute portfolio).

## One-time bootstrap (manual)

Cost: effectively zero (a few KB of state, KMS key about 1 USD/month while it exists, no compute).

1. Account hygiene first: enable MFA on the root user, create a budget alert (e.g. 5 USD), then stop using root. Use an admin IAM Identity Center (SSO) or IAM user for everything below.
2. Authenticate (`aws sso login` or equivalent) and pick a unique state bucket name:

   ```bash
   REGION=us-east-1
   STATE_BUCKET=sbp-tfstate-$(aws sts get-caller-identity --query Account --output text)
   aws s3api create-bucket --bucket "$STATE_BUCKET" --region "$REGION"   # outside us-east-1 add: --create-bucket-configuration LocationConstraint=$REGION
   aws s3api put-bucket-versioning --bucket "$STATE_BUCKET" --versioning-configuration Status=Enabled
   aws s3api put-bucket-encryption --bucket "$STATE_BUCKET" --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
   aws s3api put-public-access-block --bucket "$STATE_BUCKET" --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
   ```

   The state bucket is deliberately outside this config (chicken-and-egg), so it is created by hand once.
3. Init with the backend values (nothing is hardcoded in `backend.tf`; locking uses an S3 lock file, Terraform >= 1.10):

   ```bash
   cd terraform
   terraform init -backend-config="bucket=$STATE_BUCKET" \
                  -backend-config="key=secure-batch-pipeline/terraform.tfstate" \
                  -backend-config="region=$REGION"
   ```
4. Review and apply (`github_repo` is `owner/secure-batch-pipeline`; `name_prefix` 3-24 chars of `a-z0-9-`):

   ```bash
   terraform plan  -var github_repo=OWNER/secure-batch-pipeline -var name_prefix=sbp -var state_bucket=$STATE_BUCKET
   terraform apply -var github_repo=OWNER/secure-batch-pipeline -var name_prefix=sbp -var state_bucket=$STATE_BUCKET
   ```
5. Read `terraform output pipeline_role_arn` and `plan_role_arn` and store them as GitHub Actions variables for the OIDC workflows (Phase 2); the write workflow must be `.github/workflows/<workflow_file>` on `main`. No long-lived keys.

## Destroy

```bash
terraform destroy -var github_repo=OWNER/secure-batch-pipeline -var name_prefix=sbp -var state_bucket=$STATE_BUCKET
```

Buckets are versioned and not `force_destroy`: empty all versions and delete markers first, or destroy fails by design.
The KMS key is scheduled for deletion (7-day window). Then delete the state bucket manually.
