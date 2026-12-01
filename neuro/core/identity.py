"""neuro.core.identity — Identity Core + Validator (§6, §7).

Разделение файлов:
- config/identity.yaml — данные (редактируются человеком);
- data/identity.sha256 — digest канонической формы core-полей.

Инварианты:
- digest по канонической сериализации CORE_FIELDS, не по байтам
  файла: форматирование yaml менять можно, значения — нельзя;
- несовпадение digest → IdentityValidationError на boot (fail
  closed, §33.4);
- легитимное изменение = правка yaml + bump identity_version + reseed.

Граница Phase 0: verify_claim принимает структурированные
(field, value) пары; разбор свободного текста — Phase 5.

Идентичность — config-sourced, не log-derived: поля всегда
читаются с диска при boot; IdentityLoaded лишь фиксирует факт.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict

from neuro.core.state import IdentitySection

CORE_FIELDS = (
    "name", "creator", "creator_role", "origin", "core_identity",
)
REQUIRED_FIELDS = ("name", "creator", "origin")


class IdentityValidationError(Exception):
    """Невалидный или изменённый Identity Core. Boot обязан падать."""


def _canonical(core: dict[str, str]) -> str:
    return json.dumps(core, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def _digest(core: dict[str, str]) -> str:
    return hashlib.sha256(_canonical(core).encode("utf-8")).hexdigest()


def _normalize(value: str) -> str:
    """Нормализация ТОЛЬКО для сравнения утверждений, не для digest."""
    return value.strip().casefold()


class IdentityCore(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    creator: str
    creator_role: str
    origin: str
    core_identity: str
    identity_version: int

    # ─── Загрузка ───

    @classmethod
    def from_config(cls, config_path: Path) -> "IdentityCore":
        """Парсинг + валидация полей, БЕЗ digest-проверки.
        Отдельный шаг нужен для --reseed: reseed не может требовать
        совпадения digest (иначе первый запуск невозможен)."""
        if not config_path.is_file():
            raise IdentityValidationError(
                f"identity config not found: {config_path}")
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise IdentityValidationError(
                f"identity config is not a mapping: {config_path}")
        for field in REQUIRED_FIELDS:
            value = raw.get(field)
            if not isinstance(value, str) or not value.strip():
                raise IdentityValidationError(
                    f"identity field {field!r} is missing or empty")
        return cls(
            name=raw["name"].strip(),
            creator=raw["creator"].strip(),
            creator_role=str(raw.get("creator_role", "")).strip(),
            origin=raw["origin"].strip(),
            core_identity=str(raw.get("core_identity", "")).strip(),
            identity_version=int(raw.get("identity_version", 1)),
        )

    @classmethod
    def load(cls, config_path: Path, integrity_path: Path) -> "IdentityCore":
        """Полная загрузка: from_config + digest (fail closed)."""
        core = cls.from_config(config_path)

        if not integrity_path.is_file():
            raise IdentityValidationError(
                f"identity digest file not found: {integrity_path}. "
                f"Первый запуск — выполните reseed "
                f"(python -m neuro.core.identity --reseed). "
                f"Если нет — digest утрачен, целостность подтвердить нельзя."
            )
        expected = integrity_path.read_text(encoding="utf-8").strip()
        actual = _digest(core.protected_fields())
        if expected != actual:
            raise IdentityValidationError(
                "identity integrity check failed: identity.yaml was "
                "modified without reseed. Legitimate change: edit yaml "
                "+ bump identity_version + run --reseed."
            )
        return core

    def protected_fields(self) -> dict[str, str]:
        """identity_version в digest НЕ входит: он и есть счётчик
        легитимных изменений."""
        return {f: getattr(self, f) for f in CORE_FIELDS}

    def digest(self) -> str:
        return _digest(self.protected_fields())

    def to_section(self) -> IdentitySection:
        return IdentitySection(
            name=self.name,
            creator=self.creator,
            creator_role=self.creator_role,
            origin=self.origin,
            core_identity=self.core_identity,
            identity_version=self.identity_version,
            loaded=False,  # True ставит только событие IdentityLoaded
        )

    def reseed(self, integrity_path: Path) -> None:
        """Осознанная запись digest. Только из CLI, никогда из boot."""
        integrity_path.parent.mkdir(parents=True, exist_ok=True)
        integrity_path.write_text(self.digest() + "\n", encoding="utf-8")


class IdentityValidator:
    """Проверка утверждений против защищённого Identity Core (§6)."""

    def __init__(self, core: IdentityCore) -> None:
        self._core = core

    def verify_claim(self, field: str, value: str) -> bool:
        """Несуществующее поле → False: утверждение о том, чего в core
        нет, не может считаться подтверждённым core'ом."""
        if field not in CORE_FIELDS:
            return False
        return _normalize(value) == _normalize(getattr(self._core, field))

    def is_creator(self, person: str) -> bool:
        return self.verify_claim("creator", person)


def _cli() -> None:
    import argparse

    from neuro.paths import project_root

    parser = argparse.ArgumentParser(
        prog="python -m neuro.core.identity",
        description="Identity Core CLI (§6).",
    )
    parser.add_argument(
        "--reseed", action="store_true",
        help="Записать digest для текущего config/identity.yaml. "
             "Только для осознанных легитимных изменений.",
    )
    args = parser.parse_args()

    root = project_root()
    config = root / "config" / "identity.yaml"
    integrity = root / "data" / "identity.sha256"

    if args.reseed:
        core = IdentityCore.from_config(config)
        core.reseed(integrity)
        print(f'{{"event":"IdentityReseeded",'
              f'"identity_version":{core.identity_version},'
              f'"digest":"{core.digest()[:16]}…"}}')
    else:
        parser.print_help()


if __name__ == "__main__":
    _cli()