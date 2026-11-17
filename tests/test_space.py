"""Plan B of the final test (Hugging Face Space): the files that get pushed keep the cost and secret rules."""
import importlib.util
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPACE = ROOT / "infra" / "space"
GATEWAY = ROOT.parent / "llm-gateway"


def load_build():
    spec = importlib.util.spec_from_file_location("build_space", ROOT / "scripts" / "build_space.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_space_listens_on_the_port_a_space_exposes_and_does_not_run_as_root():
    docker = (SPACE / "Dockerfile").read_text(encoding="utf-8")
    start = (SPACE / "start.sh").read_text(encoding="utf-8")
    readme = (SPACE / "README.md").read_text(encoding="utf-8")

    assert "USER user" in docker and "EXPOSE 7860" in docker and "--port 7860" in start
    assert "sdk: docker" in readme and "app_port: 7860" in readme


def test_no_secret_is_written_in_the_space_files():
    for path in SPACE.iterdir():
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"(gsk_|AIza|sk-ant-|hf_)[A-Za-z0-9_\-]{10,}", text), path
    start = (SPACE / "start.sh").read_text(encoding="utf-8")
    assert "GW_GROQ_API_KEY" not in start  # it arrives as a Space secret, the script only inherits it


def test_the_routes_use_only_free_groq_models_and_no_cache():
    routes = (SPACE / "routes.yaml").read_text(encoding="utf-8")

    assert "anthropic" not in routes and "provider: groq" in routes and "cache: false" in routes


@pytest.mark.skipif(not GATEWAY.exists(), reason="the sibling llm-gateway repo is not available")
def test_the_build_assembles_the_space_without_secrets_tests_or_caches(tmp_path):
    out = tmp_path / "space"

    load_build().build(out, ROOT, GATEWAY)

    names = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    for needed in ("Dockerfile", "start.sh", "routes.yaml", "README.md", "uv.lock", "pyproject.toml",
                   "gateway/pyproject.toml", "gateway/uv.lock", "gateway/config/providers.yaml",
                   "services/api/pyproject.toml", "packages/ragcore/pyproject.toml"):
        assert needed in names, needed
    assert not [n for n in names if n.endswith((".env", "clients.yaml", ".pyc")) or "/tests/" in n
                or "__pycache__" in n or ".venv" in n]
    assert b"\r" not in (out / "start.sh").read_bytes()  # a CRLF script does not run on Linux


def test_env_file_fills_only_missing_and_non_empty(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("envfile", ROOT / "scripts" / "envfile.py")
    envfile = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(envfile)
    load_env_file = envfile.load_env_file

    f = tmp_path / ".env.space"
    f.write_text("# c\nA_KEY=one\nB_KEY=\nC_KEY=\"two\"\nD_KEY=kept\n", encoding="utf-8")
    monkeypatch.delenv("A_KEY", raising=False)
    monkeypatch.delenv("B_KEY", raising=False)
    monkeypatch.delenv("C_KEY", raising=False)
    monkeypatch.setenv("D_KEY", "already")
    try:
        assert load_env_file(f) == ["A_KEY", "C_KEY"]
        assert os.environ["A_KEY"] == "one" and os.environ["C_KEY"] == "two"
        assert "B_KEY" not in os.environ and os.environ["D_KEY"] == "already"
    finally:
        for k in ("A_KEY", "C_KEY"):
            os.environ.pop(k, None)


def test_the_tunnel_script_finds_the_public_address_and_keeps_secrets_off_the_command_line():
    path = ROOT / "scripts" / "final_test_tunnel.py"
    spec = importlib.util.spec_from_file_location("final_test_tunnel", path)
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(ROOT / "scripts"))
    log = "INF Requesting new quick Tunnel\nINF |  https://calm-river-1234.trycloudflare.com  |\n"
    assert module.find_tunnel_url(log) == "https://calm-river-1234.trycloudflare.com"
    assert module.find_tunnel_url("INF starting") is None
    source = path.read_text(encoding="utf-8")
    assert '"HF_TOKEN": ""' in source  # the Hugging Face token never goes to the tunnel
    assert all(f'"{name}"' in source for name in module.SECRETS)
    assert "-e\", name" in source or '("-e", name)' in source  # by name, never name=value


def test_aws_secrets_script_passes_values_through_a_file_not_the_command_line(monkeypatch):
    path = ROOT / "scripts" / "aws_put_secrets.py"
    spec = importlib.util.spec_from_file_location("aws_put_secrets", path)
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(ROOT / "scripts"))
    seen = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        value_arg = command[command.index("--value") + 1]
        seen["file_text"] = Path(value_arg.removeprefix("file:///").removeprefix("file://")).read_text("utf-8")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    module.put("QDRANT_API_KEY", "s3cr3t-value", "/p", "us-east-1")

    assert "s3cr3t-value" not in " ".join(seen["command"])
    assert seen["file_text"] == "s3cr3t-value"
