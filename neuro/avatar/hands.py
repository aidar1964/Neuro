"""neuro.avatar.hands — руки и жесты через кастомные параметры VTS.

У рта, глаз и бровей есть стандартные входные параметры VTube Studio,
у рук нет: их заводят как кастомные параметры
(ParameterCreationRequest), и один раз руками привязывают к
параметрам Live2D в настройках модели (Parameter Setup) — без
привязки жесты не двигают ничего.

Своего соединения у модуля нет: он создаёт параметры через request
клиента моста и отдаёт значения кадров в его 4-герцовый цикл
инъекций. Инъектор один, плагин один, лицо и его параметры не
трогаются. VTS держит инъектированные значения около секунды, так
что 4 Гц хватает с запасом; в простое модуль молчит, после жеста
один раз отдаёт нули.

Несуществующий параметр в инъекции — API-ошибка, рвущая канал моста:
в кадры идут только параметры, чьё создание подтвердил список
параметров VTS. Ошибка создания «параметр уже существует» — успех:
параметр и правда есть.
"""
from __future__ import annotations

import contextlib
import math
import re
import time
from collections.abc import Callable, Mapping

from neuro.avatar.vtube_studio import VtubeStudioClient, VtubeStudioError

# Кастомные параметры рук: имя (4–32 символа, буквы и цифры), диапазон
# и нейтраль. VTS сам вернёт их к нейтрали, если инъекции кончились.
HAND_PARAMETERS: Mapping[str, tuple[float, float, float]] = {
    "HandLeftX": (-1.0, 1.0, 0.0),
    "HandLeftY": (-1.0, 1.0, 0.0),
    "HandLeftOpen": (0.0, 1.0, 0.0),
    "HandRightX": (-1.0, 1.0, 0.0),
    "HandRightY": (-1.0, 1.0, 0.0),
    "HandRightOpen": (0.0, 1.0, 0.0),
}

# Жест: длительность в секундах и функция (время, плавность) →
# значения. Плавность 0..1 гасит края, чтобы рука не дёргалась в позу
# и обратно. 1 Гц при темпе моста 4 Гц — четыре отсчёта на период.
GESTURES: Mapping[
    str, tuple[float, Callable[[float, float], dict[str, float]]]
] = {
    "помахать": (2.5, lambda seconds, envelope: {
        "HandRightY": 0.9 * envelope,
        "HandRightX": 0.5 * math.sin(2 * math.pi * seconds) * envelope,
        "HandRightOpen": envelope,
    }),
    "поднять руки": (2.0, lambda seconds, envelope: {
        "HandLeftY": envelope, "HandRightY": envelope,
        "HandLeftOpen": envelope, "HandRightOpen": envelope,
    }),
    "сердечко": (2.5, lambda seconds, envelope: {
        "HandLeftX": 0.4 * envelope, "HandRightX": -0.4 * envelope,
        "HandLeftY": 0.6 * envelope, "HandRightY": 0.6 * envelope,
        "HandLeftOpen": 0.3 * envelope, "HandRightOpen": 0.3 * envelope,
    }),
}

# Маркер жеста в реплике Нейро (--chat): её воля над руками, как
# маркеры эмоций — её воля над лицом. В скобках допускается и
# «поднять_руки»: модели удобнее писать пробел, но и нижнее
# подчёркивание не теряем.
GESTURE_PATTERN = re.compile(
    r"\s*\[(помахать|поднять[_ ]руки|сердечко)\]", re.IGNORECASE)


def _canonical(name: str) -> str:
    return name.casefold().replace("_", " ")


def cut_gesture_marker(text: str) -> tuple[str, str | None]:
    """Маркер жеста в реплике → имя жеста. Берётся ПОСЛЕДНИЙ маркер,
    из показа вырезаются все: бракетки создатель не видит (те же
    правила, что у маркеров эмоций в reactions.extract_mood_command)."""
    gesture: str | None = None
    for match in GESTURE_PATTERN.finditer(text):
        gesture = _canonical(match.group(1))
    if gesture is None:
        return text, None
    return GESTURE_PATTERN.sub("", text).strip(), gesture


def _envelope(seconds: float, duration: float, fade: float = 0.4) -> float:
    """Плавные вход/выход жеста: 0 на краях, 1 в середине."""
    return max(0.0, min(1.0, seconds / fade, (duration - seconds) / fade))


class Hands:
    """Кастомные параметры рук и текущий жест. Создание параметров
    подтверждается списком VTS; clock инъецируется в тестах."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._active: tuple[str, float] | None = None
        self._rest_needed = False
        self.created: frozenset[str] = frozenset()

    async def ensure_parameters(self, client: VtubeStudioClient) -> dict:
        """Создать параметры рук и подтвердить их списком VTS. Ответ
        InputParameterListRequest возвращается мосту: он из того же
        списка берёт параметры лица. Ошибка создания (например,
        «параметр уже существует») — не повод падать: правда о живых
        параметрах только в ответе списка."""
        for name, (low, high, default) in HAND_PARAMETERS.items():
            with contextlib.suppress(VtubeStudioError):
                await client.request("ParameterCreationRequest", {
                    "parameterName": name,
                    "explanation": f"Neuro hands: {name}",
                    "min": low, "max": high, "defaultValue": default,
                })
        listing = await client.input_parameters()
        names = {
            item.get("name")
            for item in (
                list(listing.get("defaultParameters") or [])
                + list(listing.get("customParameters") or []))
            if isinstance(item, dict)
        }
        self.created = frozenset(
            name for name in names
            if isinstance(name, str)) & HAND_PARAMETERS.keys()
        return listing

    def trigger(self, name: str) -> None:
        """Запустить жест; неизвестное имя — ничего не происходит."""
        canonical = _canonical(name)
        if canonical in GESTURES:
            self._active = (canonical, self._clock())

    def frame(self) -> dict[str, float]:
        """Значения для текущего тика моста. В простое — пусто, ничего
        лишнего не шлём; после жеста один раз нули. Без подтверждённых
        параметров — всегда пусто: несуществующий параметр в инъекции
        рвёт канал."""
        if not self.created:
            return {}
        if self._active is not None:
            name, started = self._active
            duration, move = GESTURES[name]
            seconds = self._clock() - started
            if seconds < duration:
                values = {param: 0.0 for param in self.created}
                values.update({
                    param: value
                    for param, value
                    in move(seconds, _envelope(seconds, duration)).items()
                    if param in self.created
                })
                return {param: round(value, 4)
                        for param, value in values.items()}
            self._active = None
            self._rest_needed = True
        if self._rest_needed:
            self._rest_needed = False
            return {param: 0.0 for param in self.created}
        return {}
