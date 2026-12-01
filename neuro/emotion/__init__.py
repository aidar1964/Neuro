"""neuro.emotion — Phase 5 (§11): эмоции как состояние системы.

Шесть компонентов (§11), редьюсер от событий, затухание к базовой
линии по времени (§9.3: через timestamp события). Эмоции без влияния
на поведение — декорация (§11.1), поэтому хуки обязательны:
frustration ↑ -> короче patience; confidence ↑ -> быстрее typing.
"""
from neuro.emotion.engine import EmotionEngine, EmotionState

__all__ = ["EmotionEngine", "EmotionState"]
