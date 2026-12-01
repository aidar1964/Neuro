"""neuro.avatar.demo — проверка моста на живом VTube Studio (--avatar-demo).

Четыре реакции §24 по очереди на настоящей модели, затем спокойствие.
Экран и документы Нейро не трогаются, журнал событий не пишется:
это проверка канала, а не жизнь.
"""
from __future__ import annotations

import asyncio
import json
from typing import Callable

from neuro.avatar.reactions import (
    PARAMETER_IDS,
    AvatarMood,
    blend_frame,
    parameter_frame,
)
from neuro.avatar.vtube_studio import (
    VtubeStudioClient,
    VtubeStudioTimeout,
    VtubeStudioUnavailable,
)

DEMO_MOODS = (
    AvatarMood.INTEREST,
    AvatarMood.JOY,
    AvatarMood.SURPRISE,
    AvatarMood.ANNOYANCE,
    AvatarMood.CALM,
)


async def run_demo(
    client: VtubeStudioClient,
    *,
    seconds_per_mood: float = 2.0,
    tick_s: float = 0.25,   # как в мосте: 10 Гц заливали сервер VTS
    transition_s: float = 0.35,
    max_slow: int = 3,
    printer: Callable[[str], None] = print,
) -> dict:
    """Подключиться, показать реакции и вернуться в спокойствие."""
    await client.connect()
    try:
        auth = await client.authenticate()
        info = await client.input_parameters()
        names = {
            item.get("name")
            for item in (
                list(info.get("defaultParameters") or [])
                + list(info.get("customParameters") or []))
            if isinstance(item, dict)
        }
        available = frozenset(
            name for name in names if isinstance(name, str)) & PARAMETER_IDS
        if not available:
            raise VtubeStudioUnavailable(
                "the loaded model has none of the expected parameters: "
                + ", ".join(sorted(PARAMETER_IDS)))
        printer(json.dumps({
            "event": "AvatarDemo",
            "step": "connected",
            "model": str(info.get("modelName") or ""),
            "vts_version": auth.vts_version,
            "parameters": sorted(available),
        }, ensure_ascii=False))

        slow = 0

        async def inject(frame: dict[str, float]) -> None:
            """Как в мосте: один медленный ответ — не смерть канала."""
            nonlocal slow
            try:
                await client.inject_parameters(frame)
                slow = 0
            except VtubeStudioTimeout:
                slow += 1
                if slow >= max_slow:
                    raise

        frame = parameter_frame(AvatarMood.CALM, available)
        await inject(frame)
        steps = max(1, int(round(seconds_per_mood / tick_s)))
        for mood in DEMO_MOODS:
            printer(json.dumps({
                "event": "AvatarDemo",
                "step": "mood",
                "mood": mood.value,
            }, ensure_ascii=False))
            target = parameter_frame(mood, available)
            for _ in range(steps):
                frame = blend_frame(frame, target, tick_s / transition_s)
                await inject(frame)
                await asyncio.sleep(tick_s)
        return {
            "model": str(info.get("modelName") or ""),
            "parameters": sorted(available),
        }
    finally:
        await client.close()
