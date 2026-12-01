"""neuro.persona.model — Persona model (Phase 5.3, §12).

Черты характера как шкалы 0..1 (базовые значения из §12: остроумная,
дерзкая, умеренно саркастичная, может спорить и говорить «нет»,
чёрный юмор, эмоциональная, играет глупость ради шутки — но не тупая).
Рост (§7 mutable) — медленный дрейф черт от опыта: успех укрепляет
уверенность-черту, серии падений добавляют осторожность.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

DRIFT_STEP = 0.02        # шаг дрейфа за значимый опыт
DRIFT_CAP = 0.1          # максимум суммарного дрейфа от базовой линии


class PersonaState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Черты (§12): шкалы 0..1
    wit: float = 0.8            # остроумие
    sass: float = 0.7           # дерзость
    sarcasm: float = 0.6        # умеренный сарказм
    boldness: float = 0.7       # спорить и говорить «нет»
    dark_humor: float = 0.5     # чёрный юмор
    emotionality: float = 0.7   # эмоциональность
    playfulness: float = 0.6    # изображать глупость ради шутки
    caution: float = 0.4        # осмотрительность (анти-«тупая»)

    # Опыт (§7 Growth): накопленные сдвиги черт от базы
    drift: dict[str, float] = Field(default_factory=dict)


_TRAITS = ("wit", "sass", "sarcasm", "boldness", "dark_humor",
           "emotionality", "playfulness", "caution")

# Опыт -> направление дрейфа
_GROWTH_DIRECTIONS = {
    "success": {"boldness": +DRIFT_STEP, "caution": -DRIFT_STEP},
    "failure": {"caution": +DRIFT_STEP, "boldness": -DRIFT_STEP},
}


def apply_growth(persona: "PersonaState", outcome: str) -> dict[str, float]:
    """Медленный дрейф черт от опыта (§7 Growth: эмоциональные
    паттерны). Дрейф ограничен ±DRIFT_CAP от базовой линии черты.
    Возвращает применённые сдвиги {черта: дельта}."""
    direction = _GROWTH_DIRECTIONS.get(outcome)
    if not direction:
        return {}
    applied: dict[str, float] = {}
    drift = dict(persona.drift)
    for trait, delta in direction.items():
        capped = max(-DRIFT_CAP, min(DRIFT_CAP, drift.get(trait, 0.0) + delta))
        drift[trait] = round(capped, 4)
        new_value = _clamp_trait(_BASE_TRAITS[trait] + capped)
        applied_delta = round(new_value - getattr(persona, trait), 4)
        if applied_delta:
            applied[trait] = applied_delta
        setattr(persona, trait, new_value)
    persona.drift = drift
    return applied


_BASE_TRAITS = {
    "wit": 0.8, "sass": 0.7, "sarcasm": 0.6, "boldness": 0.7,
    "dark_humor": 0.5, "emotionality": 0.7, "playfulness": 0.6,
    "caution": 0.4,
}


def _clamp_trait(value: float) -> float:
    return max(0.0, min(1.0, value))
