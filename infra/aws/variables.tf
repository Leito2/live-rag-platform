variable "region" {
  description = "AWS region. us-east-1 is next to Groq's free tier; Qdrant Cloud can be anywhere."
  type        = string
  default     = "us-east-1"
}

variable "instance_type" {
  description = "Must be one the AWS Free Plan allows (checked in tests/test_infra.py). 2 GB of RAM fits the API + gateway (~0.6 GB)."
  type        = string
  default     = "t3.small"
}

variable "allowed_cidr" {
  description = "Who may call the API, as a CIDR: your own address, e.g. \"203.0.113.7/32\". No default on purpose: the API has no login and every question spends free-tier quota."
  type        = string
}

variable "bundle_path" {
  description = "tar.gz of the build context made by scripts/build_space.py (see docs/FINAL_TEST.md)."
  type        = string
  default     = "../../dist/space.tgz"
}

variable "secrets_prefix" {
  description = "SSM Parameter Store prefix holding QDRANT_URL, QDRANT_API_KEY and GW_GROQ_API_KEY. Created by hand with the AWS CLI, never by Terraform, so no key reaches the state file."
  type        = string
  default     = "/rag-final-test"
}

variable "alert_email" {
  description = "Optional: an address to warn when forecast spend passes 1 USD. Empty skips the budget."
  type        = string
  default     = ""
}
