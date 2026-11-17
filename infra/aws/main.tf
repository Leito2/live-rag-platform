# Final test on AWS inside the Free Plan (ADR-0006): ONE small EC2 instance runs the same container as the
# local tunnel test (query API + gateway), the index is Qdrant Cloud and the model is Groq's free tier.
# No NAT gateway, load balancer, database or Kubernetes: those are what turn credits into a bill.
# `terraform destroy` removes everything.

data "aws_caller_identity" "me" {}

data "aws_ssm_parameter" "ami" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

data "aws_vpc" "default" {
  default = true
}

locals {
  bundle_key = "space.tgz"
}

resource "aws_s3_bucket" "bundle" {
  bucket        = "rag-final-test-${data.aws_caller_identity.me.account_id}-${var.region}"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "bundle" {
  bucket                  = aws_s3_bucket.bundle.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_object" "bundle" {
  bucket = aws_s3_bucket.bundle.id
  key    = local.bundle_key
  source = var.bundle_path
  etag   = filemd5(var.bundle_path)
}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "app" {
  name               = "rag-final-test"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

data "aws_iam_policy_document" "app" {
  statement {
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.bundle.arn}/${local.bundle_key}"]
  }
  statement {
    actions   = ["ssm:GetParameter"]
    resources = ["arn:aws:ssm:${var.region}:${data.aws_caller_identity.me.account_id}:parameter${var.secrets_prefix}/*"]
  }
}

resource "aws_iam_role_policy" "app" {
  name   = "read-bundle-and-secrets"
  role   = aws_iam_role.app.id
  policy = data.aws_iam_policy_document.app.json
}

resource "aws_iam_instance_profile" "app" {
  name = "rag-final-test"
  role = aws_iam_role.app.name
}

resource "aws_security_group" "app" {
  name        = "rag-final-test"
  description = "HTTP from the owner only; all outbound"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "API"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = [var.allowed_cidr]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "app" {
  ami                    = data.aws_ssm_parameter.ami.value
  instance_type          = var.instance_type
  iam_instance_profile   = aws_iam_instance_profile.app.name
  vpc_security_group_ids = [aws_security_group.app.id]

  user_data = templatefile("${path.module}/bootstrap.sh.tftpl", {
    bucket     = aws_s3_bucket.bundle.id
    bundle_key = local.bundle_key
    region     = var.region
    prefix     = var.secrets_prefix
  })
  user_data_replace_on_change = true

  metadata_options {
    http_tokens = "required" # IMDSv2 only
  }

  root_block_device {
    volume_size = 20
    volume_type = "gp3"
  }

  tags = { Name = "rag-final-test" }

  depends_on = [aws_s3_object.bundle]
}

resource "aws_budgets_budget" "final_test" {
  count        = var.alert_email == "" ? 0 : 1
  name         = "rag-final-test"
  budget_type  = "COST"
  limit_amount = "1"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.alert_email]
  }
}
