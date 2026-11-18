output "raw_bucket" {
  value = aws_s3_bucket.data["raw"].id
}

output "curated_bucket" {
  value = aws_s3_bucket.data["curated"].id
}

output "quarantine_bucket" {
  value = aws_s3_bucket.data["quarantine"].id
}

output "role_arn" {
  value = aws_iam_role.pipeline.arn
}

output "kms_key_arn" {
  value = aws_kms_key.data.arn
}
