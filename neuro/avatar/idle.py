"""neuro.avatar.idle — микродвижения спокойного аватара.

Пока Нейро молчит и спокойна, она не статуя: взгляд гуляет, веки
моргают, голова чуть покачивается и время от времени наклоняется —
как живой человек в кадре. У hiyori_vts корпус и шаг привязаны к углам
головы, так что за наклоном головы мягко следует всё тело (файл модели,
2026-11-30).

Чистая функция времени: без сети и без asyncio — мост зовёт frame(now)
каждый тик и подмешивает ответ к своему кадру. Случайность живёт в
Random(seed): в тестах движение воспроизводится.

Диапазоны — входы VTube Studio и привязки модели: FaceAngleX/Z −30..30,
FaceAngleY −20..20 (градусы); EyeRightX/Y −1..1 (в модели этими входами
едут оба глаза). Веки — EyeOpenLeft/Right 0..1: в покое мост шлёт их
только в момент моргания, в остальное время их держит палитра.
"""
from __future__ import annotations

import math
import random

HEAD_AXES = ("FaceAngleX", "FaceAngleY", "FaceAngleZ")
GAZE_AXES = ("EyeRightX", "EyeRightY")
LIDS = ("EyeOpenLeft", "EyeOpenRight")

# Небольшая поза головы: цель меняется раз в head_s, амплитуда в градусах.
HEAD_LIMITS = {"FaceAngleX": 9.0, "FaceAngleY": 5.0, "FaceAngleZ": 6.0}
HEAD_S = (5.0, 9.0)
HEAD_SETTLE_S = 0.9            # время подхода к позе (экспонента)

# Покачивание на месте — два медленных синуса, сложены с позой.
SWAY = {"FaceAngleZ": (1.6, 7.0), "FaceAngleY": (1.0, 5.3)}

# Взгляд: цель раз в gaze_s, подход быстрый.
GAZE_LIMITS = {"EyeRightX": 0.35, "EyeRightY": 0.2}
GAZE_S = (1.5, 4.0)
GAZE_SETTLE_S = 0.25

# Моргание: раз в blink_s; быстрое закрытие, плато, открытие. Веки
# закрываются до конца — до 0.0: с «приоткрытым» минимумом через них
# была видна радужка (живой прогон 2026-12-01). Плато длинное: модель
# сглаживает веки (Smoothing 10 в её настройках) и за короткое плато не
# успевает сомкнуть их — создатель видел радужку и при плато 0.25 с.
BLINK_S = (2.5, 6.0)
BLINK_CLOSE_S = 0.06
BLINK_HOLD_S = 0.4
BLINK_OPEN_S = 0.2
BLINK_LEN_S = BLINK_CLOSE_S + BLINK_HOLD_S + BLINK_OPEN_S
BLINK_FIRST_S = (0.4, 1.5)     # первое моргание — вскоре после старта

# Большое движение раз в big_s: наклон или кивок с плавными краями.
BIG_S = (15.0, 30.0)
BIG_FADE_S = 0.4
BIG_MOVES = (
    ("FaceAngleZ", 13.0, 1.4),     # голова набок и обратно
    ("FaceAngleX", 15.0, 1.3),     # повернулась в сторону
    ("FaceAngleY", -9.0, 0.9),     # кивнула
    ("FaceAngleY", 6.0, 1.1),      # подбородок вверх — смотрит повыше
)


def _envelope(seconds: float, duration: float, fade: float) -> float:
    """0 на краях, 1 в середине."""
    return max(0.0, min(1.0, seconds / fade, (duration - seconds) / fade))


def _blink_envelope(seconds: float) -> float:
    """0 → 1 (закрыты) → 0: закрытие быстрое, плато, открытие."""
    if seconds < BLINK_CLOSE_S:
        return max(0.0, seconds / BLINK_CLOSE_S)
    seconds -= BLINK_CLOSE_S
    if seconds < BLINK_HOLD_S:
        return 1.0
    seconds -= BLINK_HOLD_S
    if seconds < BLINK_OPEN_S:
        return 1.0 - seconds / BLINK_OPEN_S
    return 0.0


def _approach(current: float, target: float, dt: float, settle: float,
              ) -> float:
    if dt <= 0:
        return current
    return target + (current - target) * math.exp(-dt / settle)


class IdleLife:
    """Микродвижения покоя. frame(now) — значения для одного тика;
    ключей, которых нет у модели, мост не пошлёт."""

    def __init__(self, *, seed: int | None = None) -> None:
        self._rng = random.Random(seed)
        self._head = dict.fromkeys(HEAD_AXES, 0.0)
        self._head_target = dict.fromkeys(HEAD_AXES, 0.0)
        self._head_until = 0.0
        self._gaze = dict.fromkeys(GAZE_AXES, 0.0)
        self._gaze_target = dict.fromkeys(GAZE_AXES, 0.0)
        self._gaze_until = 0.0
        self._blink_at = self._rng.uniform(*BLINK_FIRST_S)
        self._blink = None              # (начало, длительность)
        self._big_at = self._rng.uniform(*BIG_S)
        self._big = None                # (ось, амплитуда, начало, длина)
        self._last: float | None = None

    def _between(self, limits: tuple[float, float]) -> float:
        return self._rng.uniform(*limits)

    def frame(self, now: float) -> dict[str, float]:
        if self._last is None:
            self._last = now
        dt = now - self._last
        self._last = now

        # Поза головы: новая маленькая цель, когда срок старой вышел.
        if now >= self._head_until:
            self._head_until = now + self._between(HEAD_S)
            for axis in HEAD_AXES:
                limit = HEAD_LIMITS[axis]
                self._head_target[axis] = self._rng.uniform(-limit, limit)
        # Взгляд гуляет чаще.
        if now >= self._gaze_until:
            self._gaze_until = now + self._between(GAZE_S)
            for axis in GAZE_AXES:
                limit = GAZE_LIMITS[axis]
                self._gaze_target[axis] = self._rng.uniform(-limit, limit)
        for axis in HEAD_AXES:
            self._head[axis] = _approach(
                self._head[axis], self._head_target[axis], dt,
                HEAD_SETTLE_S)
        for axis in GAZE_AXES:
            self._gaze[axis] = _approach(
                self._gaze[axis], self._gaze_target[axis], dt,
                GAZE_SETTLE_S)

        # Моргание: близкие события, короткие веки.
        if self._blink is not None and now >= self._blink[0] + self._blink[1]:
            self._blink = None
        if self._blink is None and now >= self._blink_at:
            self._blink = (now, BLINK_LEN_S)
            self._blink_at = now + self._between(BLINK_S)

        # Большое движение.
        if self._big is not None and now >= self._big[2] + self._big[3]:
            self._big = None
        if self._big is None and now >= self._big_at:
            axis, amplitude, duration = self._rng.choice(BIG_MOVES)
            if self._rng.random() < 0.5:
                amplitude = -amplitude
            self._big = (axis, amplitude, now, duration)
            self._big_at = now + self._between(BIG_S)

        frame: dict[str, float] = {}
        for axis, value in self._head.items():
            sway = SWAY.get(axis)
            extra = (sway[0] * math.sin(2 * math.pi * now / sway[1])
                     if sway else 0.0)
            frame[axis] = round(value + extra, 3)
        for axis, value in self._gaze.items():
            frame[axis] = round(value, 3)
        if self._big is not None:
            axis, amplitude, started, duration = self._big
            frame[axis] = round(
                frame.get(axis, 0.0)
                + amplitude * _envelope(now - started, duration,
                                        BIG_FADE_S), 3)
        if self._blink is not None:
            closed = 1.0 - _blink_envelope(now - self._blink[0])
            for lid in LIDS:
                frame[lid] = round(closed, 3)
        return frame
