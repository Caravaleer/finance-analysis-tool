"""Guard against the deploy manifest and the pip manifest drifting apart.

Vercel installs runtime dependencies from pyproject.toml, while local setup
and CI use requirements.txt. If they differ, tests pass but production fails
to import.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _requirements() -> set[str]:
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith(("#", "-"))}


def test_pyproject_dependencies_match_requirements_txt():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = set(pyproject["project"]["dependencies"])
    assert declared, "pyproject.toml must list runtime dependencies; Vercel installs only these"
    assert declared == _requirements()
