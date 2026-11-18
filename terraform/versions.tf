terraform {
  # >= 1.10 for S3-native state locking (use_lockfile) in backend.tf.
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0" # exact version pinned by the committed .terraform.lock.hcl
    }
  }
}

# No credentials needed for fmt/validate; they are only read at plan/apply.
provider "aws" {
  region = var.region

  default_tags {
    tags = {
      project    = "secure-batch-pipeline"
      managed-by = "terraform"
    }
  }
}
