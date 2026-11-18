# Terraform

> **PENDING AWS ACCOUNT (Phase 2): none of this has been applied.**
> Written and statically checked only (`fmt`, `validate`, Checkov). No plan has ever run against AWS.

Creates: three S3 buckets (`raw`, `curated`, `quarantine`; the pipeline also writes a quarantine location), one KMS key
(rotation on, alias `alias/<name_prefix>-data`), the GitHub OIDC provider and one least-privilege role.
Bucket names: `<name_prefix>-<account-id>-<raw|curated|quarantine>` (account id from `aws_caller_identity`, resolved at plan time only).

Controls on every bucket: versioning, SSE-KMS with bucket key, all four public-access blocks, lifecycle (abort multipart after 7 days, noncurrent versions expire after 30 days; current objects are never expired).

Role trust: audience `sts.amazonaws.com`, `sub` exact-matched to `repo:<github_repo>:ref:refs/heads/main` and `repo:<github_repo>:pull_request`. A `repo:...:*` wildcard would also admit tags, any branch and any environment. Policy: S3 list/get/put/delete on the three buckets, `kms:Decrypt/GenerateDataKey/DescribeKey` on the one key. No IAM, EC2 or account-wide rights.

Phase 2 note: the same role serves smoke tests and CI plan. A separate read-only plan role (state read, `Describe*`/`Get*`/`List*`) would be wiser for `pull_request` runs. Not built yet.

## Local checks (no AWS credentials)

```bash
bash scripts/tfcheck.sh   # fmt -check, init -backend=false, validate, Checkov (pinned Docker images)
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
   terraform plan  -var github_repo=OWNER/secure-batch-pipeline -var name_prefix=sbp
   terraform apply -var github_repo=OWNER/secure-batch-pipeline -var name_prefix=sbp
   ```
5. Read `terraform output role_arn` and store it as a GitHub Actions variable for the OIDC workflow (Phase 2). No long-lived keys.

## Destroy

```bash
terraform destroy -var github_repo=OWNER/secure-batch-pipeline -var name_prefix=sbp
```

Buckets are versioned and not `force_destroy`: empty all versions and delete markers first, or destroy fails by design.
The KMS key is scheduled for deletion (7-day window). Then delete the state bucket manually.
