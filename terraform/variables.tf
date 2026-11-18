variable "github_repo" {
  description = "GitHub repository allowed to assume the roles, as owner/name. Case-sensitive: must match GitHub's casing exactly."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repo))
    error_message = "github_repo must look like owner/name."
  }
}

variable "region" {
  description = "AWS region for all resources."
  type        = string
  default     = "us-east-1"
}

variable "name_prefix" {
  description = "Prefix for bucket and role names. Lowercase letters, digits, hyphens; 3-24 chars; starts and ends alphanumeric."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{1,22}[a-z0-9]$", var.name_prefix))
    error_message = "name_prefix must be 3-24 chars of lowercase letters, digits and hyphens, starting and ending with a letter or digit."
  }
}

variable "workflow_file" {
  description = "File name under .github/workflows allowed to assume the write role (pinned via job_workflow_ref)."
  type        = string
  default     = "ci.yml"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+\\.ya?ml$", var.workflow_file))
    error_message = "workflow_file must be a file name ending in .yml or .yaml (no path)."
  }
}

variable "state_bucket" {
  description = "Name of the Terraform state bucket (created by hand, see README). The plan role gets read access to the state object only."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", var.state_bucket))
    error_message = "state_bucket must be a valid S3 bucket name."
  }
}

variable "state_key" {
  description = "Object key of the Terraform state file in state_bucket. Must match the key passed to -backend-config."
  type        = string
  default     = "secure-batch-pipeline/terraform.tfstate"
}
