data "aws_caller_identity" "current" {}

locals {
  # raw/curated per the spec; quarantine is where the pipeline parks rejected rows.
  buckets = toset(["raw", "curated", "quarantine"])

  # Account id in the name keeps the globally unique S3 namespace collision-free.
  bucket_names = { for b in local.buckets : b => "${var.name_prefix}-${data.aws_caller_identity.current.account_id}-${b}" }
}

# ---------- KMS ----------

data "aws_iam_policy_document" "kms" {
  # Key policies must use Resource "*": in a key policy it means "this key", not all keys.
  # checkov:skip=CKV_AWS_109:Key policy Resource "*" is self-referential; the root-account admin statement is the AWS default and prevents an unmanageable key.
  # checkov:skip=CKV_AWS_111:Same as CKV_AWS_109: "*" in a key policy is this key only.
  # checkov:skip=CKV_AWS_356:Same as CKV_AWS_109: "*" in a key policy is this key only.
  statement {
    sid       = "AccountAdmin"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${data.aws_caller_identity.current.account_id}:root"]
    }
  }

  statement {
    sid       = "PipelineRoleUse"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = [aws_iam_role.pipeline.arn]
    }
  }
}

resource "aws_kms_key" "data" {
  description             = "${var.name_prefix} data buckets"
  enable_key_rotation     = true
  deletion_window_in_days = 7
  policy                  = data.aws_iam_policy_document.kms.json
}

resource "aws_kms_alias" "data" {
  name          = "alias/${var.name_prefix}-data"
  target_key_id = aws_kms_key.data.key_id
}

# ---------- S3 ----------

resource "aws_s3_bucket" "data" {
  # checkov:skip=CKV_AWS_18:No access-log bucket: portfolio scope, no compute, no other consumers. A logs bucket would itself need SSE-S3 plus its own skips. Use CloudTrail S3 data events if auditing is needed.
  # checkov:skip=CKV_AWS_144:No cross-region replication: single-region portfolio, extra cost, data is reproducible from the pipeline.
  # checkov:skip=CKV2_AWS_62:No event notifications: the batch pipeline is scheduled, not event-driven.
  for_each = local.buckets

  bucket = local.bucket_names[each.key]
}

resource "aws_s3_bucket_versioning" "data" {
  for_each = local.buckets

  bucket = aws_s3_bucket.data[each.key].id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  for_each = local.buckets

  bucket = aws_s3_bucket.data[each.key].id
  rule {
    bucket_key_enabled = true
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.data.arn
    }
  }
}

resource "aws_s3_bucket_public_access_block" "data" {
  for_each = local.buckets

  bucket                  = aws_s3_bucket.data[each.key].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "data" {
  for_each = local.buckets

  bucket = aws_s3_bucket.data[each.key].id

  # Versioning is on, so old versions are the cost risk. Current objects are never
  # expired or tiered here: retention of the data itself is the owner's call.
  rule {
    id     = "cleanup"
    status = "Enabled"
    filter {}

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
    noncurrent_version_expiration {
      noncurrent_days = 30
    }
  }

  depends_on = [aws_s3_bucket_versioning.data]
}

# ---------- GitHub OIDC ----------

# No thumbprint_list: AWS validates GitHub's certificate via its trusted CA store.
resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

# sub is pinned to main and pull_request runs of one repo (exact match, no wildcard):
# repo:owner/name:* would also admit tags, other branches and any environment.
data "aws_iam_policy_document" "trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values = [
        "repo:${var.github_repo}:ref:refs/heads/main",
        "repo:${var.github_repo}:pull_request",
      ]
    }
  }
}

resource "aws_iam_role" "pipeline" {
  name                 = "${var.name_prefix}-pipeline"
  assume_role_policy   = data.aws_iam_policy_document.trust.json
  max_session_duration = 3600
}

data "aws_iam_policy_document" "pipeline" {
  statement {
    sid       = "ListBuckets"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [for b in aws_s3_bucket.data : b.arn]
  }
  statement {
    sid       = "ObjectAccess"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = [for b in aws_s3_bucket.data : "${b.arn}/*"]
  }
  statement {
    sid       = "UseDataKey"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [aws_kms_key.data.arn]
  }
}

resource "aws_iam_role_policy" "pipeline" {
  name   = "data-access"
  role   = aws_iam_role.pipeline.id
  policy = data.aws_iam_policy_document.pipeline.json
}
