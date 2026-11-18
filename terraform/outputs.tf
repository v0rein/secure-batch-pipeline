output "raw_bucket" {
  description = "Name of the raw bucket."
  value       = aws_s3_bucket.data["raw"].id
}

output "curated_bucket" {
  description = "Name of the curated bucket."
  value       = aws_s3_bucket.data["curated"].id
}

output "quarantine_bucket" {
  description = "Name of the quarantine bucket."
  value       = aws_s3_bucket.data["quarantine"].id
}

output "pipeline_role_arn" {
  description = "ARN of the write role (main branch, pinned workflow)."
  value       = aws_iam_role.pipeline.arn
}

output "plan_role_arn" {
  description = "ARN of the read-only plan role (pull_request runs)."
  value       = aws_iam_role.plan.arn
}

output "kms_key_arn" {
  description = "ARN of the KMS key encrypting the data buckets."
  value       = aws_kms_key.data.arn
}
