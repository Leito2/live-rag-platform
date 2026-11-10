variable "project_id" { type = string }
variable "region" {
  type    = string
  default = "us-central1"
}
variable "billing_account" {
  type        = string
  description = "Billing account ID for the budget alert (created FIRST)."
}
variable "budget_usd" {
  type    = number
  default = 5
}
variable "image_tag" {
  type    = string
  default = "final-test"
}
variable "qdrant_url" {
  type        = string
  description = "Qdrant Cloud free-tier cluster URL (the key goes in Secret Manager as qdrant-api-key)."
}
