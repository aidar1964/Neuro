"""neuro.body.human.typing — человеческие паузы при вводе (§5).

Только математика. Возвращает план (символ, задержка_перед_ним).

Опечатки-и-исправления — Phase 5, вместе с эмоциями (frustration ↑).
"""
from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass(frozen=True)
class TypingProfile:
    cps_base: float = 8.0
    cps_jitter: float = 0.35
    pause_after_dot: float = 0.35
    pause_after_comma: float = 0.18
    pause_after_space: float = 0.08
    pre_type_pause_range: tuple[float, float] = (0.04, 0.14)


def _base_delay(profile: TypingProfile, rng: random.Random) -> float:
    base = 1.0 / profile.cps_base
    return max(0.005, base * (1.0 + rng.uniform(-profile.cps_jitter,
                                                 profile.cps_jitter)))


def _extra_pause(prev_char: str, profile: TypingProfile) -> float:
    if prev_char in ".!?":
        return profile.pause_after_dot
    if prev_char in ",;:":
        return profile.pause_after_comma
    if prev_char == " ":
        return profile.pause_after_space
    return 0.0


def plan_typing(
    text: str, profile: TypingProfile, rng: random.Random,
) -> list[tuple[str, float]]:
    """Список (символ, задержка_перед_вводом). Первый — pre_type_pause."""
    if not text:
        return []

    plan: list[tuple[str, float]] = []
    pre = rng.uniform(*profile.pre_type_pause_range)
    plan.append((text[0], pre))

    for i in range(1, len(text)):
        prev = text[i - 1]
        cur = text[i]
        delay = _base_delay(profile, rng) + _extra_pause(prev, profile)
        plan.append((cur, delay))

    return plan