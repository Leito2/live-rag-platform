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


AWS = ROOT / "infra" / "aws"
AWS_TF = "\n".join(p.read_text(encoding="utf-8") for p in sorted(AWS.glob("*.tf")))


def test_aws_final_test_declares_no_service_that_bills_by_the_hour():
    forbidden = ("aws_nat_gateway", "aws_lb", "aws_db_instance", "aws_rds_", "aws_eks_", "aws_ecs_",
                 "aws_elasticache", "aws_opensearch", "aws_msk_", "aws_kinesis", "aws_eip")
    assert not [name for name in forbidden if re.search(rf'resource "{name}', AWS_TF)]
    assert len(re.findall(r'resource "aws_instance"', AWS_TF)) == 1


def test_aws_instance_type_is_a_small_free_plan_type_and_the_api_is_not_open_to_the_world():
    default = re.search(r'variable "instance_type".*?default\s*=\s*"([^"]+)"', AWS_TF, re.S).group(1)
    assert default in {"t3.micro", "t3.small", "t4g.micro", "t4g.small"}
    cidr = re.search(r'variable "allowed_cidr" \{.*?\n\}', AWS_TF, re.S).group(0)
    assert not re.search(r"^\s*default\s*=", cidr, re.M)  # the owner must say who may call the API
    assert "0.0.0.0/0" not in re.search(r'ingress \{.*?\n  \}', AWS_TF, re.S).group(0)


def test_aws_secrets_never_enter_terraform_and_the_instance_reads_only_its_prefix():
    assert 'resource "aws_ssm_parameter"' not in AWS_TF
    assert "secrets_prefix}/*" in AWS_TF
    assert 'http_tokens = "required"' in AWS_TF
    for path in AWS.iterdir():
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"(gsk_|AIza|sk-ant-|hf_)[A-Za-z0-9_\-]{10,}", text)
