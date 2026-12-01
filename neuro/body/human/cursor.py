"""neuro.body.human.cursor — человечные траектории курсора (§5).

Только математика: без pynput, без Win32. Кривые Безье + ease-out +
микродрожь. Тестируется чисто, работает везде.

Прямая линия курсора — самый узнаваемый признак бота.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

Point = tuple[int, int]


@dataclass(frozen=True)
class CursorProfile:
    """Человеческие параметры. Бюджет атомарного действия ~1.5–2 с."""
    min_duration_s: float = 0.22
    max_duration_s: float = 0.55
    distance_for_max: float = 1200.0
    curvature: float = 0.30
    overshoot_prob: float = 0.18
    overshoot_px: float = 14.0
    jitter_px: float = 1.6
    steps_per_second: int = 90


def _bezier(p0, p1, p2, p3, t):
    u = 1.0 - t
    x = (u**3 * p0[0] + 3 * u**2 * t * p1[0]
         + 3 * u * t**2 * p2[0] + t**3 * p3[0])
    y = (u**3 * p0[1] + 3 * u**2 * t * p1[1]
         + 3 * u * t**2 * p2[1] + t**3 * p3[1])
    return (int(round(x)), int(round(y)))


def _ease_out(t: float) -> float:
    """Разгон быстрый, торможение у цели — не наоборот."""
    return 1.0 - (1.0 - t) ** 2.2


def plan_movement(
    start: Point, end: Point, profile: CursorProfile, rng: random.Random,
) -> list[tuple[Point, float]]:
    """Список (позиция, задержка до неё). Последняя точка — точно end."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    dist = (dx * dx + dy * dy) ** 0.5

    if dist < 2.0:
        return [(end, 0.0)]

    if rng.random() < profile.overshoot_prob and dist > 40:
        nx, ny = dx / dist, dy / dist
        over = (int(end[0] + nx * profile.overshoot_px
                    + rng.uniform(-1, 1) * 3),
                int(end[1] + ny * profile.overshoot_px
                    + rng.uniform(-1, 1) * 3))
        phase1 = _plan_no_overshoot(start, over, profile, rng)
        pause = [(over, rng.uniform(0.04, 0.09))]
        phase2 = _plan_no_overshoot(over, end, profile, rng)
        return phase1 + pause + phase2

    return _plan_no_overshoot(start, end, profile, rng)


def _plan_no_overshoot(
    start: Point, end: Point, profile: CursorProfile, rng: random.Random,
) -> list[tuple[Point, float]]:
    dx, dy = end[0] - start[0], end[1] - start[1]
    dist = (dx * dx + dy * dy) ** 0.5
    if dist < 2.0:
        return [(end, 0.0)]

    frac = min(dist / profile.distance_for_max, 1.0)
    duration = profile.min_duration_s + frac * (
        profile.max_duration_s - profile.min_duration_s)

    mx, my = start[0] + dx / 2, start[1] + dy / 2
    nx, ny = -dy / dist, dx / dist
    bend = rng.uniform(-1.0, 1.0) * profile.curvature * dist
    p1 = (mx + nx * bend * 0.6, my + ny * bend * 0.6)
    p2 = (mx + nx * bend, my + ny * bend)

    steps = max(2, int(duration * profile.steps_per_second))
    plan: list[tuple[Point, float]] = []
    prev_t = 0.0
    for i in range(1, steps + 1):
        t = _ease_out(i / steps)
        pos = _bezier(start, p1, p2, end, t)
        if i < steps:
            pos = (pos[0] + int(rng.gauss(0, profile.jitter_px)),
                   pos[1] + int(rng.gauss(0, profile.jitter_px)))
        dt = (t - prev_t) * duration
        prev_t = t
        plan.append((pos, dt))
    return plan