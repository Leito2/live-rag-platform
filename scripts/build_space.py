"""Assemble the Hugging Face Space repository in ``dist/space`` (git-ignored): the final-test plan B.

    python scripts/build_space.py            # then follow docs/FINAL_TEST.md (plan B) to push it

The Space gets the API and its workspace, the sibling llm-gateway (source and non-secret config only) and
the files of ``infra/space``. Nothing secret is copied: no ``.env``, no ``clients.yaml``, no tests.
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GATEWAY = ROOT.parent / "llm-gateway"
WORKSPACE = ("packages", "services", "ingest", "kb", "eval")
ROOT_FILES = ("pyproject.toml", "uv.lock")
GATEWAY_FILES = ("pyproject.toml", "README.md", "uv.lock")
GATEWAY_CONFIG = ("providers.yaml", "prices.yaml", "cache.yaml")
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", ".venv", "tests", ".pytest_cache", ".ruff_cache",
                              "*.egg-info", ".env", "clients.yaml", "*.onnx", "node_modules")


def build(out: Path, root: Path = ROOT, gateway: Path = GATEWAY) -> None:
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for name in WORKSPACE:
        shutil.copytree(root / name, out / name, ignore=SKIP)
    for name in ROOT_FILES:
        shutil.copy2(root / name, out / name)
    (out / "gateway" / "config").mkdir(parents=True)
    for name in GATEWAY_FILES:
        shutil.copy2(gateway / name, out / "gateway" / name)
    shutil.copytree(gateway / "src", out / "gateway" / "src", ignore=SKIP)
    for name in GATEWAY_CONFIG:
        shutil.copy2(gateway / "config" / name, out / "gateway" / "config" / name)
    for path in (root / "infra" / "space").iterdir():
        text = path.read_bytes().replace(b"\r\n", b"\n")  # the container is Linux: scripts must be LF
        (out / path.name).write_bytes(text)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "space"
    build(target)
    print(f"Space repository ready in {target}")
