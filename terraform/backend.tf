# Remote state in S3 with S3-native locking (no DynamoDB table needed on TF >= 1.10).
# Nothing is hardcoded: supply bucket/key/region at init time, see README.md:
#   terraform init -backend-config="bucket=<state-bucket>" \
#                  -backend-config="key=secure-batch-pipeline/terraform.tfstate" \
#                  -backend-config="region=<region>"
terraform {
  backend "s3" {
    encrypt      = true
    use_lockfile = true
  }
}
