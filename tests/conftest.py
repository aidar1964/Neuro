"""Правила, общие для всех контрактов."""
from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def crop_dir(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("debug_display")


@pytest.fixture(autouse=True)
def _crops_never_in_real_data(crop_dir: Path, monkeypatch) -> None:
    """Неудачный поиск кнопки и проверка текста сохраняют кроп для
    диагностики, а шаг без debug_dir пишет его в настоящую
    data/debug_display. В тестах кропы уходят только во временную
    папку."""
    import neuro.cognition.handlers as handlers

    monkeypatch.setattr(handlers, "_DEBUG_DISPLAY_DIR", crop_dir)
