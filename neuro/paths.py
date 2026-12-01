"""neuro.paths — корень проекта для CLI и точки входа."""
from __future__ import annotations

import os
from pathlib import Path


def project_root() -> Path:
    env = os.environ.get("NEURO_ROOT")
    if env:
        return Path(env).resolve()
    return Path(__file__).resolve().parents[1]