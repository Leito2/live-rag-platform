# M7 (PLAN.md §7, §10.2, ADR-0004): everything the final test needs on Google Cloud, inside the free trial.
# Rule: `terraform validate` anytime; `apply` ONLY during the final test, after the budget alert below exists.
# `make gcp-final-test` ends with `terraform destroy` (the BigQuery dataset in bigquery.tf is not part of it).

locals {
  apis = [
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "secretmanager.googleapis.com",
    "billingbudgets.googleapis.com",
    "bigquery.googleapis.com",
  ]
  images = {
    api     = "${var.region}-docker.pkg.dev/${var.project_id}/rag/api:${var.image_tag}"
    gateway = "${var.region}-docker.pkg.dev/${var.project_id}/rag/llm-gateway:${var.image_tag}"
  }
}

resource "google_project_service" "apis" {
  for_each           = toset(local.apis)
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# --- Budget alert: created FIRST, before any Cloud Run service exists -------------------------------------
resource "google_billing_budget" "final_test" {
  billing_account = var.billing_account
  display_name    = "rag-final-test"
  amount {
    specified_amount {
      currency_code = "USD"
      units         = tostring(var.budget_usd)
    }
  }
  threshold_rules { threshold_percent = 0.5 }
  threshold_rules { threshold_percent = 0.9 }
  threshold_rules {
    threshold_percent = 1.0
    spend_basis       = "FORECASTED_SPEND"
  }
  depends_on = [google_project_service.apis]
}

# --- Images (<250 MB each, deleted with the repository on destroy) -----------------------------------------
resource "google_artifact_registry_repository" "rag" {
  project       = var.project_id
  location      = var.region
  repository_id = "rag"
  format        = "DOCKER"
  depends_on    = [google_project_service.apis]
}

# --- Secrets: names only; the values are added by .github/workflows/deploy.yml from GitHub secrets --------
resource "google_secret_manager_secret" "secrets" {
  for_each  = toset(["qdrant-api-key", "gateway-client-key", "groq-api-key", "google-api-key", "gateway-admin-key-sha256"])
  project   = var.project_id
  secret_id = each.value
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_service_account" "runtime" {
  project      = var.project_id
  account_id   = "rag-runtime"
  display_name = "Cloud Run runtime for rag-api and llm-gateway"
}

resource "google_secret_manager_secret_iam_member" "runtime_reads" {
  for_each  = google_secret_manager_secret.secrets
  project   = var.project_id
  secret_id = each.value.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

# --- llm-gateway: private, only rag-api calls it ----------------------------------------------------------
resource "google_cloud_run_v2_service" "gateway" {
  project  = var.project_id
  name     = "llm-gateway"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"
  template {
    service_account = google_service_account.runtime.email
    scaling {
      min_instance_count = 0
      max_instance_count = 2
    }
    containers {
      image = local.images.gateway
      resources {
        limits = { cpu = "1", memory = "1Gi" }
      }
      env {
        name  = "GW_ENV"
        value = "prod"
      }
      env {
        name  = "GW_CACHE_BACKEND"
        value = "memory"
      }
      env {
        name  = "GW_RATE_LIMIT_BACKEND"
        value = "memory"
      }
      env {
        name  = "GW_BUDGET_BACKEND"
        value = "memory"
      }
      env {
        name  = "GW_RUN_BUDGET_USD"
        value = "0"
      }
      dynamic "env" {
        for_each = { GW_GROQ_API_KEY = "groq-api-key", GW_GOOGLE_API_KEY = "google-api-key",
        GW_ADMIN_KEY_SHA256 = "gateway-admin-key-sha256" }
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.secrets[env.value].secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }
  depends_on = [google_secret_manager_secret_iam_member.runtime_reads]
}

# --- rag-api: public (the final test calls it from outside), min 0 / max 2 instances ----------------------
resource "google_cloud_run_v2_service" "api" {
  project  = var.project_id
  name     = "rag-api"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"
  template {
    service_account = google_service_account.runtime.email
    timeout         = "300s" # SSE streams are long-lived (PLAN risk R6)
    scaling {
      min_instance_count = 0
      max_instance_count = 2
    }
    containers {
      image = local.images.api
      resources {
        limits = { cpu = "1", memory = "1Gi" }
      }
      env {
        name  = "QDRANT_URL"
        value = var.qdrant_url
      }
      env {
        name  = "GATEWAY_URL"
        value = google_cloud_run_v2_service.gateway.uri
      }
      env {
        name  = "AGENT"
        value = "graph"
      }
      dynamic "env" {
        for_each = { QDRANT_API_KEY = "qdrant-api-key", GATEWAY_API_KEY = "gateway-client-key" }
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.secrets[env.value].secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }
}

resource "google_cloud_run_v2_service_iam_member" "public" {
  for_each = { api = google_cloud_run_v2_service.api, gateway = google_cloud_run_v2_service.gateway }
  project  = var.project_id
  location = var.region
  name     = each.value.name
  role     = "roles/run.invoker"
  member   = "allUsers" # both services check their own API keys; the final test is short and then destroyed
}

output "api_url" {
  value = google_cloud_run_v2_service.api.uri
}
