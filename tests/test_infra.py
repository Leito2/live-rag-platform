"""Seam 14 (M7): the cloud files keep the promises of PLAN §7 without a Terraform binary or a GCP account.

`terraform validate` (make tf-plan) is the real syntax check; these tests guard the cost rules, so a
careless edit cannot turn the free-trial final test into a bill.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TF = (ROOT / "infra" / "gcp" / "main.tf").read_text(encoding="utf-8")


def test_cloud_run_scales_to_zero_with_at_most_two_instances():
    mins = re.findall(r"min_instance_count\s*=\s*(\d+)", TF)
    maxs = re.findall(r"max_instance_count\s*=\s*(\d+)", TF)

    assert mins == ["0", "0"] and maxs == ["2", "2"]


def test_a_budget_alert_exists_and_the_deploy_creates_it_before_any_service():
    assert 'resource "google_billing_budget" "final_test"' in TF
    deploy = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    final_apply = deploy.index("terraform -chdir=infra/gcp apply -auto-approve\n")
    assert deploy.index("google_billing_budget.final_test") < final_apply


def test_no_paid_service_is_declared():
    forbidden = ("google_sql_", "google_dataproc", "google_compute_instance", "google_redis",
                 "google_container_cluster")
    assert not [name for name in forbidden if name in TF]


def test_secrets_hold_names_only_and_no_key_is_written_in_the_files():
    for path in [*(ROOT / "infra").rglob("*.tf"), ROOT / ".github" / "workflows" / "deploy.yml"]:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"(gsk_|AIza|sk-ant-)[A-Za-z0-9_\-]{10,}", text), path


def test_the_deploy_workflow_is_manual_only():
    deploy = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")

    assert re.search(r"^on:\n  workflow_dispatch:", deploy, re.M) and "push:" not in deploy


def test_the_destroy_keeps_the_analytics_dataset():
    deploy = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    destroy = deploy[deploy.index("terraform -chdir=infra/gcp destroy"):]

    assert "google_bigquery_dataset" not in destroy


def test_the_cloud_run_image_listens_on_port_and_does_not_run_as_root():
    docker = (ROOT / "infra" / "cloudrun.Dockerfile").read_text(encoding="utf-8")

    assert "${PORT" in docker and "USER app" in docker
