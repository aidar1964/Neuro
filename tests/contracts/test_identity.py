"""Contract tests для IdentityCore / IdentityValidator (§39.1)."""
from __future__ import annotations

from pathlib import Path

import pytest

from neuro.core.events import Event
from neuro.core.identity import (
    IdentityCore, IdentityValidationError, IdentityValidator,
)
from neuro.core.state import NeuroState

VALID_YAML = """\
name: Neuro
creator: Айдар
creator_role: создатель
origin: локальный компьютер
core_identity: искусственная личность
identity_version: 1
"""


def _setup(tmp_path: Path, yaml_text: str = VALID_YAML) -> tuple[Path, Path]:
    config = tmp_path / "identity.yaml"
    config.write_text(yaml_text, encoding="utf-8")
    integrity = tmp_path / "identity.sha256"
    IdentityCore(
        name="Neuro", creator="Айдар", creator_role="создатель",
        origin="локальный компьютер", core_identity="искусственная личность",
        identity_version=1,
    ).reseed(integrity)
    return config, integrity


def test_core_loads_from_yaml(tmp_path):
    config, integrity = _setup(tmp_path)
    core = IdentityCore.load(config, integrity)
    assert core.name == "Neuro" and core.creator == "Айдар"


def test_missing_required_field_fails(tmp_path):
    config, integrity = _setup(tmp_path)
    config.write_text("name: Neuro\norigin: локальный компьютер\n",
                      encoding="utf-8")
    with pytest.raises(IdentityValidationError, match="creator"):
        IdentityCore.load(config, integrity)


def test_missing_config_fails(tmp_path):
    with pytest.raises(IdentityValidationError, match="not found"):
        IdentityCore.load(tmp_path / "nope.yaml", tmp_path / "nope.sha256")


def test_missing_digest_fails(tmp_path):
    config, _ = _setup(tmp_path)
    with pytest.raises(IdentityValidationError, match="digest file not found"):
        IdentityCore.load(config, tmp_path / "gone.sha256")


def test_modified_yaml_fails_integrity(tmp_path):
    config, integrity = _setup(tmp_path)
    config.write_text(
        VALID_YAML.replace("Айдар", "Кто-то другой"), encoding="utf-8")
    with pytest.raises(IdentityValidationError, match="integrity check failed"):
        IdentityCore.load(config, integrity)


def test_yaml_reformatting_does_not_break_integrity(tmp_path):
    config, integrity = _setup(tmp_path)
    reformatted = "# комментарий\n\n" + VALID_YAML.replace(
        "name: Neuro", 'name:   "Neuro"')
    config.write_text(reformatted, encoding="utf-8")
    assert IdentityCore.load(config, integrity).name == "Neuro"


def test_reseed_accepts_legitimate_change(tmp_path):
    config, integrity = _setup(tmp_path)
    # Правим yaml согласованно: origin + identity_version.
    updated = VALID_YAML.replace(
        "origin: локальный компьютер", "origin: новый дом"
    ).replace("identity_version: 1", "identity_version: 2")
    config.write_text(updated, encoding="utf-8")

    # Реальный сценарий CLI --reseed: читаем yaml через from_config,
    # записываем digest от того, что в файле.
    core = IdentityCore.from_config(config)
    core.reseed(integrity)

    loaded = IdentityCore.load(config, integrity)
    assert loaded.origin == "новый дом"
    assert loaded.identity_version == 2

def test_is_creator_true(tmp_path):
    config, integrity = _setup(tmp_path)
    v = IdentityValidator(IdentityCore.load(config, integrity))
    assert v.is_creator("Айдар") is True
    assert v.is_creator("  айдар  ") is True


def test_is_creator_false(tmp_path):
    config, integrity = _setup(tmp_path)
    v = IdentityValidator(IdentityCore.load(config, integrity))
    assert v.is_creator("Аноним") is False
    assert v.is_creator("") is False


def test_verify_claim_unknown_field_is_false(tmp_path):
    config, integrity = _setup(tmp_path)
    v = IdentityValidator(IdentityCore.load(config, integrity))
    assert v.verify_claim("bank_account", "whatever") is False


def test_identityloaded_marks_state(tmp_path):
    config, integrity = _setup(tmp_path)
    core = IdentityCore.load(config, integrity)

    state = NeuroState()
    state.identity = core.to_section()
    assert state.identity.loaded is False

    state.apply(Event(id=1, timestamp=1.0, type="IdentityLoaded"))
    assert state.identity.loaded is True
    assert state.identity.creator == "Айдар"