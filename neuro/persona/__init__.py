"""neuro.persona — Phase 5.3 (§12): личность как состояние системы.

Черты характера — данные со шкалами, не статичный промпт. Рост
(§7 mutable: мнения, привычки, эмоциональные паттерны) — медленный
дрейф от опыта; Core Identity (§7 fixed) остаётся за identity digest
и здесь не трогается.
"""
from neuro.persona.model import PersonaState, apply_growth

__all__ = ["PersonaState", "apply_growth"]
