"""Final test, plan C: the Space image on THIS machine behind a free Cloudflare quick tunnel (no card).

    uv run python scripts/final_test_tunnel.py            # needs Docker, .env.space (Qdrant Cloud + Groq key)

Plan B (a Hugging Face Space) is paid for free accounts today and GCP needs a card, so the same container
that would have run on the Space runs here: the query API and the llm-gateway in one image, the index in
Qdrant Cloud, the model on Groq's free tier. A `cloudflared` container exposes it at a public
`https://<random>.trycloudflare.com` URL and `final_test_remote.py` asks the question set through that URL.
It measures the real network path and the cloud index; it does NOT measure a cloud host's cold start: the
README says so. The URL is random and lives only while this script runs; both containers are removed at
the end. Secrets are passed to Docker by name (never on a command line) and nothing secret is printed.
"""
import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx
from build_space import build
from envfile import load_env_file

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "rag/space:tunnel"
NETWORK = "rag-tunnel-net"
APP, TUNNEL = "rag-space-tunnel", "rag-cloudflared"
LOCAL_PORT = 17860
SECRETS = ("QDRANT_URL", "QDRANT_API_KEY", "GW_GROQ_API_KEY")
URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def find_tunnel_url(log: str) -> str | None:
    """The quick-tunnel address cloudflared prints once it is up."""
    match = URL.search(log)
    return match.group(0) if match else None


def docker(*args: str, check: bool = True, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], check=check, text=True, capture_output=True, **kwargs)


def wait_for(check, seconds: float, what: str):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(3)
    sys.exit(f"timed out waiting for {what}")


def healthy(url: str) -> bool:
    try:
        return httpx.get(f"{url}/healthz", timeout=10).status_code == 200
    except httpx.HTTPError:
        return False


def cleanup() -> None:
    for name in (TUNNEL, APP):
        docker("rm", "-f", name, check=False)
    docker("network", "rm", NETWORK, check=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="final test through a local container and a free tunnel")
    parser.add_argument("--n", default="30")
    parser.add_argument("--out", default="docs/results/m8/tunnel.json")
    parser.add_argument("--no-build", action="store_true", help="reuse the image of a previous run")
    args = parser.parse_args()

    load_env_file()
    missing = [name for name in SECRETS if not os.environ.get(name)]
    if missing:
        sys.exit(f"fill these in .env.space first: {', '.join(missing)}")
    cleanup()
    try:
        if not args.no_build:
            build(ROOT / "dist" / "space")
            print("building the image (the first time it downloads the model, a few minutes)", flush=True)
            docker("build", "-t", IMAGE, str(ROOT / "dist" / "space"))
        docker("network", "create", NETWORK)
        # `-e NAME` without a value makes Docker read it from this process's environment.
        docker("run", "-d", "--name", APP, "--network", NETWORK, "-p", f"127.0.0.1:{LOCAL_PORT}:7860",
               "--memory", "2g", *[a for name in SECRETS for a in ("-e", name)], IMAGE)
        local = f"http://127.0.0.1:{LOCAL_PORT}"
        wait_for(lambda: healthy(local), 180, "the API container")
        print("API and gateway are up inside the container", flush=True)
        docker("run", "-d", "--name", TUNNEL, "--network", NETWORK, "cloudflare/cloudflared:latest",
               "tunnel", "--no-autoupdate", "--url", f"http://{APP}:7860")
        public = wait_for(lambda: find_tunnel_url(docker("logs", TUNNEL, check=False).stderr), 120,
                          "the tunnel address")
        wait_for(lambda: healthy(public), 120, "the public URL")
        print("public tunnel is up; running the question set", flush=True)
        # No token: HF_TOKEN must never travel to the tunnel (empty string wins over .env.space).
        env = {**os.environ, "SPACE_URL": public, "HF_TOKEN": ""}
        subprocess.run([sys.executable, str(ROOT / "scripts" / "final_test_remote.py"), "--n", args.n,
                        "--out", args.out], check=True, env=env, cwd=ROOT)
    finally:
        cleanup()


if __name__ == "__main__":
    main()
