"""Copy the three final-test keys from `.env.space` into AWS SSM Parameter Store (SecureString).

    python scripts/aws_put_secrets.py [--region us-east-1] [--prefix /rag-final-test]

The values go through a temporary file (`--value file://...`), never on the command line, and are never
printed. Needs the AWS CLI configured with the owner's credentials. Terraform does not manage these
parameters, so no key reaches its state file (infra/aws, ADR-0006).
"""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from envfile import load_env_file

NAMES = ("QDRANT_URL", "QDRANT_API_KEY", "GW_GROQ_API_KEY")


def put(name: str, value: str, prefix: str, region: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        holder = Path(tmp) / "value"
        holder.write_text(value, encoding="utf-8")
        # the AWS CLI parses "file://C:\path" on Windows ("file:///C:/path" from Path.as_uri() fails there)
        subprocess.run(
            ["aws", "ssm", "put-parameter", "--name", f"{prefix}/{name}", "--type", "SecureString",
             "--overwrite", "--region", region, "--value", f"file://{holder.resolve()}"],
            check=True, capture_output=True, text=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="copy the final-test keys to SSM Parameter Store")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--prefix", default="/rag-final-test")
    args = parser.parse_args()
    load_env_file()
    missing = [n for n in NAMES if not os.environ.get(n)]
    if missing:
        sys.exit(f"fill these in .env.space first: {', '.join(missing)}")
    for name in NAMES:
        put(name, os.environ[name], args.prefix, args.region)
        print(f"stored {args.prefix}/{name}")


if __name__ == "__main__":
    main()
