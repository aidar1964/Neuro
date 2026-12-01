"""neuro.avatar.reactions — события и эмоции → настроение аватара (§24).

Чистые функции без часов и сети: событие Нейро превращается в одно из
четырёх выражений дорожной карты — ошибка → удивление, успех →
радость, раздражение → недовольство, интерес → более активная
реакция. Конкретные параметры Live2D берутся только те, что реально
есть в загруженной модели; лица человека мост не касается.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from enum import Enum


class AvatarMood(str, Enum):
    CALM = "calm"
    INTEREST = "interest"
    JOY = "joy"
    SURPRISE = "surprise"
    ANNOYANCE = "annoyance"


# Стандартные входные параметры VTube Studio, которыми мост умеет
# красить. У hiyori_vts (файл модели, 2026-11-30) брови слушают один вход
# Brows 0..1: 0 — опущены и сведены (злость), 0.5 — нейтраль, 1 — подняты
# (удивление); BrowLeftY/BrowRightY и FaceAngry в ней не привязаны, и
# все дни до этого брови просто не двигались — злость выходила грустью.
# Оба набора шлются вместе: в другой модели может быть привязано
# другое, а непривязанный вход модель молча игнорирует. Глаза
# (прищур/широкие) делают радость и удивление читаемыми. Рамки ниже
# фильтруются по тому, что реально есть у загруженной модели.
# Углы головы и взгляд — не для настроения, а для микродвижений покоя
# (idle.py); в палитре настроений их нет.
PARAMETER_IDS = frozenset({"MouthSmile", "MouthOpen",
                           "BrowLeftY", "BrowRightY", "Brows",
                           "FaceAngry", "EyeOpenLeft", "EyeOpenRight",
                           "FaceAngleX", "FaceAngleY", "FaceAngleZ",
                           "EyeRightX", "EyeRightY"})

MOOD_PARAMETERS: Mapping[AvatarMood, Mapping[str, float]] = {
    AvatarMood.CALM: {
        "MouthSmile": 0.15, "MouthOpen": 0.0,
        "BrowLeftY": 0.0, "BrowRightY": 0.0, "Brows": 0.5,
    },
    AvatarMood.INTEREST: {
        "MouthSmile": 0.5, "MouthOpen": 0.1,
        "BrowLeftY": 0.35, "BrowRightY": 0.35, "Brows": 0.65,
        "EyeOpenLeft": 0.9, "EyeOpenRight": 0.9,
    },
    AvatarMood.JOY: {
        "MouthSmile": 1.0, "MouthOpen": 0.3,
        "BrowLeftY": 0.45, "BrowRightY": 0.45, "Brows": 0.6,
        "EyeOpenLeft": 0.35, "EyeOpenRight": 0.35,
    },
    AvatarMood.SURPRISE: {
        "MouthSmile": 0.1, "MouthOpen": 1.0,
        "BrowLeftY": 1.0, "BrowRightY": 1.0, "Brows": 1.0,
        "EyeOpenLeft": 1.0, "EyeOpenRight": 1.0,
    },
    AvatarMood.ANNOYANCE: {
        "FaceAngry": 1.0, "MouthSmile": 0.0, "MouthOpen": 0.0,
        "BrowLeftY": 0.0, "BrowRightY": 0.0, "Brows": 0.0,
        # Прищур превращает «сердитые брови» из грусти в злость: та же
        # бровь с широкими глазами читается как обида (живой прогон
        # 2026-11-28: «злость похожа на грусть»).
        "EyeOpenLeft": 0.3, "EyeOpenRight": 0.3,
    },
}

MOOD_PRIORITY = {
    AvatarMood.CALM: 0,
    AvatarMood.INTEREST: 1,
    AvatarMood.JOY: 2,
    AvatarMood.SURPRISE: 3,
    AvatarMood.ANNOYANCE: 4,
}

MOOD_HOLD_S = {
    AvatarMood.CALM: 0.0,
    AvatarMood.INTEREST: 2.0,
    AvatarMood.JOY: 2.5,
    AvatarMood.SURPRISE: 2.0,
    AvatarMood.ANNOYANCE: 3.0,
}

# Маркеры эмоций в реплике Нейро (--chat): её воля над собственным
# лицом. Карточка просит ставить маркер в конце реплики; сценарий
# вырезает его до показа и шлёт мосту команду AvatarMoodCommand.
# Покой — тоже её воля: «закрой рот», «успокойся». «Нормально» — слово,
# которое живая модель выбрала сама на просьбу закрыть рот (прогон
# 2026-11-30), когда маркера покоя у неё ещё не было.
MOOD_MARKERS: Mapping[str, AvatarMood] = {
    "радость": AvatarMood.JOY,
    "удивление": AvatarMood.SURPRISE,
    "недовольство": AvatarMood.ANNOYANCE,
    "интерес": AvatarMood.INTEREST,
    "спокойно": AvatarMood.CALM,
    "нормально": AvatarMood.CALM,
}
MARKER_PATTERN = re.compile(
    r"\s*\[(" + "|".join(MOOD_MARKERS) + r")\]", re.IGNORECASE)
# Чужой маркер: слово или два в квадратных скобках — на маркер лица
# похоже, но в списке его нет. Модель иногда придумывает свои; в скобках
# ей удобнее, чем звёздочками, а бракетки создателю показывать нельзя.
# Цифры и знаки (сноски вроде «[1]», «[см. выше]») — не маркеры.
FOREIGN_MARKER_PATTERN = re.compile(
    r"\s*\[([А-Яа-яЁёA-Za-z _-]{1,24})\]")

# Маркеры век в реплике Нейро (--chat): её воля над глазами, как маркеры
# жестов — над руками. Значение — закрыть ли глаза.
LIDS_MARKERS: Mapping[str, bool] = {
    "закрыть глаза": True,
    "открыть глаза": False,
}
LIDS_PATTERN = re.compile(
    r"\s*\[(" + "|".join(LIDS_MARKERS) + r")\]", re.IGNORECASE)


def extract_mood_command(
    text: str, *, known: Iterable[str] = (),
) -> tuple[str, AvatarMood | None]:
    """Маркер в реплике → команда лицу. Берётся ПОСЛЕДНИЙ маркер, из
    показа вырезаются все: карточка просит ставить маркер в конце, но
    живая модель ставит его где попало — хоть в середине многострочной
    реплики (живой прогон 2026-11-28), а бракетки показывать нельзя.
    Чужой маркер вырезается тоже — только без команды лицу. known —
    другие законные маркеры реплики (жесты рук): их трогать нельзя,
    их разбирает их собственный сценарий."""
    command: AvatarMood | None = None
    for match in MARKER_PATTERN.finditer(text):
        command = MOOD_MARKERS[match.group(1).casefold()]
    shown = MARKER_PATTERN.sub("", text)
    kept = {name.casefold() for name in known}
    # «поднять_руки» и «поднять руки» — один маркер.
    shown = FOREIGN_MARKER_PATTERN.sub(
        lambda match: match.group(0)
        if match.group(1).casefold().replace("_", " ") in kept else "",
        shown)
    if command is None and shown == text:
        return text, None
    return shown.strip(), command


def cut_lids_marker(text: str) -> tuple[str, bool | None]:
    """Маркер век в реплике → закрыть (True) или открыть (False) глаза.
    Берётся ПОСЛЕДНИЙ, из показа вырезаются все — те же правила, что у
    маркеров эмоций. Живой прогон 2026-12-01: на «закрой глаза и не
    открывай, пока я не скажу» Нейро ответила словами, глазами ничего
    не произошло — маркера у неё не было."""
    closed: bool | None = None
    for match in LIDS_PATTERN.finditer(text):
        closed = LIDS_MARKERS[match.group(1).casefold()]
    if closed is None:
        return text, None
    return LIDS_PATTERN.sub("", text).strip(), closed


ERROR_EVENTS = frozenset({"PlanStepFailed", "ActionFailed", "ScenarioFailed"})
BLOCKED_EVENTS = frozenset({"ActionBlocked"})
INTEREST_EVENTS = frozenset({
    "ScenarioStarted", "PlanStarted", "MemoryRecalled", "PublicThought",
})
FRUSTRATION_ANNOYED = 0.6
CURIOSITY_INTERESTED = 0.8


def mood_for_event(
    event_type: str,
    *,
    frustration: float = 0.0,
    curiosity: float = 0.5,
) -> AvatarMood | None:
    """Событие → настроение; None — аватар не меняется."""
    if event_type in BLOCKED_EVENTS:
        return AvatarMood.ANNOYANCE
    if event_type in ERROR_EVENTS:
        return (AvatarMood.ANNOYANCE if frustration >= FRUSTRATION_ANNOYED
                else AvatarMood.SURPRISE)
    if event_type == "ScenarioCompleted":
        return AvatarMood.JOY
    if event_type in INTEREST_EVENTS:
        return AvatarMood.INTEREST
    if event_type == "EmotionChanged" and curiosity >= CURIOSITY_INTERESTED:
        return AvatarMood.INTEREST
    return None


def parameter_frame(
    mood: AvatarMood, available: frozenset[str] | set[str],
) -> dict[str, float]:
    """Значения только для параметров, которые есть в модели."""
    return {
        parameter_id: value
        for parameter_id, value in MOOD_PARAMETERS[mood].items()
        if parameter_id in available
    }


def blend_frame(
    current: Mapping[str, float],
    target: Mapping[str, float],
    fraction: float,
) -> dict[str, float]:
    """Плавный шаг от текущих значений к целевым (0..1 за шаг)."""
    fraction = max(0.0, min(1.0, fraction))
    blended: dict[str, float] = {}
    for parameter_id, goal in target.items():
        start = current.get(parameter_id, goal)
        value = start + (goal - start) * fraction
        if abs(goal - value) < 0.005:
            value = goal
        blended[parameter_id] = round(value, 4)
    return blended


class MoodController:
    """Держит настроение и не даёт аватару дёргаться на каждом событии."""

    def __init__(
        self,
        *,
        hold_s: float | None = None,
        cooldown_s: float = 0.6,
    ) -> None:
        self._hold_override = hold_s
        self._cooldown_s = cooldown_s
        self.mood = AvatarMood.CALM
        self._expires_at = float("-inf")
        self._last_change_at = float("-inf")

    def _hold(self, mood: AvatarMood) -> float:
        if self._hold_override is not None:
            return self._hold_override
        return MOOD_HOLD_S[mood]

    def note(
        self,
        event_type: str,
        *,
        now: float,
        frustration: float = 0.0,
        curiosity: float = 0.5,
    ) -> AvatarMood | None:
        """Учесть событие; вернуть новое настроение или None."""
        candidate = mood_for_event(
            event_type, frustration=frustration, curiosity=curiosity)
        if candidate is None:
            return None
        if candidate == self.mood:
            self._expires_at = max(
                self._expires_at, now + self._hold(candidate))
            return None
        if (MOOD_PRIORITY[candidate] < MOOD_PRIORITY[self.mood]
                and now < self._expires_at):
            return None
        if (MOOD_PRIORITY[candidate] <= MOOD_PRIORITY[self.mood]
                and now - self._last_change_at < self._cooldown_s):
            return None
        self.mood = candidate
        self._expires_at = now + self._hold(candidate)
        self._last_change_at = now
        return candidate

    def force(self, mood: AvatarMood, *, now: float,
              hold_s: float | None = None) -> AvatarMood:
        """Прямая команда — маркер в реплике Нейро: настроение ставится
        сразу, без приоритетов и кулдауна. Это её воля, а не реакция на
        событие. hold_s длиннее обычного удержания — её волю должно быть
        видно. Покой (маркер «закрой рот») возвращает лицо в норму сразу,
        а не по истечении удержания, и держится, пока она не велит иное
        или не случится событие."""
        self.mood = mood
        if mood is AvatarMood.CALM:
            self._expires_at = float("-inf")
        else:
            self._expires_at = now + (hold_s if hold_s is not None
                                      else self._hold(mood))
        self._last_change_at = now
        return self.mood

    def current(self, now: float) -> AvatarMood:
        if self.mood is not AvatarMood.CALM and now >= self._expires_at:
            self.mood = AvatarMood.CALM
            self._last_change_at = now
        return self.mood
