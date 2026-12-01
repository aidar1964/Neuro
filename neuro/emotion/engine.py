"""neuro.emotion.engine — движок эмоций (Phase 5, §11).

Шесть компонентов: valence (-1..1), arousal, frustration, confidence,
curiosity, attention_need (0..1). observe() — редьюсер от типа события;
decay() — затухание к базовой линии по времени события (§9.3 — только
event.timestamp, никогда time.time()). changed() — заметно ли что-то
сдвинулось с последней эмиссии (антиспам для EmotionChanged).

Триггеры (§11): ошибка -> frustration ↑; успех -> relief/satisfaction ↑
(valence ↑); MemoryRecalled -> valence ↑ (узнала задачу); блокировка ->
frustration ↑; partial-проверка -> frustration ↑ немного.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict

SECONDS_PER_HOUR = 3600.0
EPSILON = 0.02  # порог «заметно изменилось» для EmotionChanged


class EmotionState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valence: float = 0.0         # -1..1: негатив/позитив
    arousal: float = 0.3         # 0..1: возбуждение
    frustration: float = 0.0     # 0..1: раздражение
    confidence: float = 0.5      # 0..1: уверенность
    curiosity: float = 0.5       # 0..1: любопытство
    attention_need: float = 0.3  # 0..1: потребность во внимании
    updated_at: float = 0.0


# Базовая линия (к ней затухание) и границы
_BASELINE = {"valence": 0.0, "arousal": 0.3, "frustration": 0.0,
             "confidence": 0.5, "curiosity": 0.5, "attention_need": 0.3}
_LIMITS = {"valence": (-1.0, 1.0)}
_DECAY_PER_HOUR = 0.15

# Триггеры: тип события -> сдвиги компонентов
_TRIGGERS: dict[str, dict[str, float]] = {
    "PlanStepFailed": {"frustration": 0.25, "valence": -0.2, "arousal": 0.1},
    "ActionFailed": {"frustration": 0.2, "valence": -0.15},
    "ActionBlocked": {"frustration": 0.3, "valence": -0.2, "arousal": 0.1},
    "ScenarioFailed": {"frustration": 0.2, "valence": -0.25},
    "PlanStepDone": {"valence": 0.05, "frustration": -0.1},
    "ScenarioCompleted": {"valence": 0.2, "frustration": -0.3,
                          "arousal": -0.1},
    "VerificationCompleted": {"confidence": 0.05, "valence": 0.05},
    "MemoryRecalled": {"valence": 0.1, "curiosity": 0.05},
}


def _clamp(component: str, value: float) -> float:
    low, high = _LIMITS.get(component, (0.0, 1.0))
    return max(low, min(high, value))


class EmotionEngine:
    """Состояние эмоций + редьюсер событий + затухание (§11)."""

    def __init__(self) -> None:
        self.state = EmotionState(updated_at=0.0)
        self._last_emitted = EmotionState()

    @property
    def frustration(self) -> float:
        return self.state.frustration

    @property
    def confidence(self) -> float:
        return self.state.confidence

    def observe(self, event_type: str, now: float) -> bool:
        """Редьюсер: сдвиги от события + затухание по времени.
        Возвращает True, если состояние заметно изменилось."""
        self._decay(now)
        shifts = _TRIGGERS.get(event_type, {})
        if shifts:
            for component, delta in shifts.items():
                setattr(
                    self.state, component,
                    _clamp(component,
                           getattr(self.state, component) + delta))
            self.state.updated_at = now
        return self.changed()

    def changed(self, epsilon: float = EPSILON) -> bool:
        for field in EmotionState.model_fields:
            if field == "updated_at":
                continue
            if abs(getattr(self.state, field)
                   - getattr(self._last_emitted, field)) >= epsilon:
                return True
        return False

    def mark_emitted(self) -> None:
        self._last_emitted = self.state.model_copy()

    def snapshot(self) -> dict:
        dump = self.state.model_dump()
        for key, value in list(dump.items()):
            dump[key] = round(value, 4)
        return dump

    def _decay(self, now: float) -> None:
        elapsed_hours = max(
            0.0, (now - self.state.updated_at) / SECONDS_PER_HOUR)
        if elapsed_hours <= 0:
            return
        for field, baseline in _BASELINE.items():
            current = getattr(self.state, field)
            moved = current + (baseline - current) * min(
                1.0, elapsed_hours * _DECAY_PER_HOUR)
            setattr(self.state, field, _clamp(field, moved))
        self.state.updated_at = now
