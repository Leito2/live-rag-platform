"""Load KEY=value lines from `.env.space` into the environment (stdlib only, no new dependency).

A variable already set in the environment wins, and empty values are skipped, so the file never hides a
missing key behind an empty string. Values are never printed.
"""
import os
from pathlib import Path

DEFAULT = Path(__file__).resolve().parent.parent / ".env.space"


def load_env_file(path: Path = DEFAULT) -> list[str]:
    """Set the variables the file defines and returns their names."""
    if not path.is_file():
        return []
    loaded: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name, value = name.strip(), value.strip().strip("\"'")
        if value and name not in os.environ:
            os.environ[name] = value
            loaded.append(name)
    return loaded
