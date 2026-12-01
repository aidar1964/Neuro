"""neuro.avatar.bridge — мост «события Нейро → выражение аватара» (§24).

Мост подписан на шину событий: успех, падение, блокировка и интерес
двигают настроение, настроение плавно переходит в значения параметров
VTube Studio. Аватар — орган, не судья: любая ошибка соединения
выключает только его, задача Нейро продолжается. Темп — 60 кадров в
секунду по расписанию и с точным системным таймером: VTS держит значения
уже от 1 раза/с (документация), но при 4 Гц движение шло ступеньками, а
при 20 «наивных» пауза системный таймер Windows (15,6 мс) превращал
кадры в 16 неравномерных (замер 2026-12-01). Снижение до 4, а до того до
10 Гц объясняли «заливанием сервера»; на деле канал рвался из-за
пропущенного пинга во время ввода (см. websocket.py). Медленные ответы
(VTS занят) — предупреждение и продолжение; рвутся только несколько
подряд.

Пока настроение спокойное, мост НЕ шлёт параметры на каждый тик: VTS
сам отпускает их через секунду, и трекинг человека снова работает.
Управление берётся только на время реакции. Но раз в idle_refresh_s
мост напоминает о себе спокойным кадром: соединения без запросов к API
VTS рвёт (живой прогон 2026-11-28 — обрывы в паузах между репликами).

О потере канала мост узнаёт сразу — от читателя клиента, а не от
следующего кадра, — и чинит его сам: три быстрые попытки, потом раз
в retry_s, пока мост работает. Сдаваться нельзя (живой прогон
2026-11-29 20:07): VTS принял подключение и замолчал, все три попытки
ушли в один и тот же сокет, мост сдался через 21 секунду — и до конца
запуска лицо не работало, пока создатель переписывался с Нейро.

Руки и жесты (Hands) едут тем же циклом: маркер жеста из реплики
Нейро ([помахать] и т.п.) запускает жест в кастомных параметрах рук
тем же циклом, лицо и его параметры не трогаются; в простое кадры рук
пусты и мост молчит как обычно.
"""
from __future__ import annotations

import asyncio
import contextlib
import ctypes
import inspect
import json
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from neuro.avatar.hands import Hands
from neuro.avatar.idle import LIDS, IdleLife
from neuro.avatar.reactions import (
    PARAMETER_IDS,
    AvatarMood,
    MoodController,
    blend_frame,
    parameter_frame,
)
from neuro.avatar.vtube_studio import (
    PARAMETER_MISSING,
    VtubeStudioApiError,
    VtubeStudioAuthDenied,
    VtubeStudioClient,
    VtubeStudioError,
    VtubeStudioTimeout,
    VtubeStudioUnavailable,
)
from neuro.core.events import Event, EventBus, Priority, new_event

Emitter = Callable[[Event], Awaitable[None]]
EmotionStateGetter = Callable[[], Any]
COMMAND_EVENT_TYPE = "AvatarMoodCommand"
REACTION_EVENT_TYPES = frozenset({
    "ScenarioStarted", "PlanStarted", "MemoryRecalled", "PublicThought",
    "ScenarioCompleted", "PlanStepFailed", "ActionFailed",
    "ScenarioFailed", "ActionBlocked", "EmotionChanged",
})
_NEUTRAL_EPSILON = 0.01
# 60 кадров в секунду — как рендерит сам VTube Studio.
TICK_S = 1.0 / 60.0


def _precise_timer(on: bool) -> None:
    """Точный системный таймер Windows. По умолчанию система будит спящий
    процесс лишь раз в 15,6 мс: пауза 50 мс превращалась то в 46, то в 63,
    то в 79 мс, и движение шло рывками (замер 2026-12-01: мост «на 20
    кадров» выдавал 16 и неравномерно). С таймером в 1 мс интервалы
    держатся с точностью до долей миллисекунды. Игровые и аудио-программы
    делают то же; выключается вместе с мостом."""
    if os.name != "nt":
        return
    try:
        winmm = ctypes.windll.winmm
        if on:
            winmm.timeBeginPeriod(1)
        else:
            winmm.timeEndPeriod(1)
    except Exception:
        pass


class AvatarBridge:
    """Живая связь настроения Нейро с моделью VTube Studio."""

    def __init__(
        self,
        client: VtubeStudioClient,
        *,
        bus: EventBus | None = None,
        emit: Emitter | None = None,
        emotion_state: EmotionStateGetter | None = None,
        controller: MoodController | None = None,
        hands: Hands | None = None,
        idle: IdleLife | None = None,
        idle_life: bool = True,
        lids_hold_s: float = 180.0,
        tick_s: float = TICK_S,
        transition_s: float = 0.35,
        max_slow: int = 3,
        reconnect_delays: tuple[float, ...] = (3.0, 6.0, 12.0),
        retry_s: float = 30.0,
        idle_refresh_s: float = 15.0,
        refusal_quiet_s: float = 10.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client = client
        self._bus = bus
        self._emit_fn = emit
        self._emotion_state = emotion_state
        self._controller = controller or MoodController()
        self._hands = hands if hands is not None else Hands()
        # Живая в покое: микродвижения головы, взгляда и век (idle.py).
        # idle инъецируется в тестах; idle_life=False возвращает мост,
        # который в покое молчит и напоминает о себе раз в 15 с.
        if idle is not None:
            self._life: IdleLife | None = idle
        else:
            self._life = IdleLife() if idle_life else None
        self._tick_s = tick_s
        self._transition_s = transition_s
        self._max_slow = max(1, max_slow)
        self._reconnect_delays = reconnect_delays
        self._retry_s = retry_s
        self._idle_refresh_s = idle_refresh_s
        self._refusal_quiet_s = refusal_quiet_s
        self._last_refusal_at = float("-inf")
        self._clock = clock
        self._available: frozenset[str] = frozenset()
        self._frame: dict[str, float] = {}
        self._slow = 0
        self._last_sent_at = float("-inf")
        self._task: asyncio.Task | None = None
        self._reconnect_task: asyncio.Task | None = None
        self._running = False
        self._subscribed = False
        # Разрыв канала читатель видит сразу — мост узнаёт сразу.
        self._client.on_disconnect = self._channel_lost
        # Закрытые по её маркеру глаза: до какого момента держать веки.
        # Страховка lids_hold_s — не остаться с закрытыми глазами
        # навсегда, если она забыла их открыть.
        self._lids_hold_s = lids_hold_s
        self._lids_closed_until: float | None = None

    @property
    def running(self) -> bool:
        return self._running

    async def start(self) -> dict:
        """Подключиться, аутентифицироваться, завести руки и узнать
        параметры модели."""
        await self._client.connect()
        await self._client.authenticate()
        # Руки: кастомные параметры создаются после аутентификации и
        # подтверждаются тем же списком параметров, что красит лицо.
        info = await self._hands.ensure_parameters(self._client)
        self._sync_parameters(info)
        self._last_sent_at = self._clock()
        self._running = True
        _precise_timer(True)
        self._task = asyncio.create_task(self._tick(), name="avatar_tick")
        if self._bus is not None and not self._subscribed:
            self._bus.subscribe_all(self._on_event)
            self._subscribed = True
        await self._emit_event(
            "AvatarConnected",
            model=str(info.get("modelName") or ""),
            parameters=sorted(self._available),
        )
        return info

    def _sync_parameters(self, info: dict) -> None:
        """Запомнить, какие из ожидаемых параметров есть у модели."""
        names = {
            item.get("name")
            for item in (
                list(info.get("defaultParameters") or [])
                + list(info.get("customParameters") or []))
            if isinstance(item, dict)
        }
        self._available = frozenset(name for name in names
                                    if isinstance(name, str)) & PARAMETER_IDS
        self._frame = dict(parameter_frame(AvatarMood.CALM, self._available))
        if not self._available:
            print(json.dumps({
                "event": "AvatarWarning",
                "reason": ("the loaded model has none of the expected "
                           "parameters: " + ", ".join(sorted(PARAMETER_IDS))),
            }, ensure_ascii=False), flush=True)

    async def _reconnect(self) -> None:
        """VTS закрыл канал или заглох: молча попробовать снова. Токен
        уже сохранён, попапа не будет.

        Три быстрые попытки может съесть VTS, который перезапускают
        или который на время перестал отвечать: он принимает
        подключение и молчит. Поэтому, когда быстрые попытки
        кончились, мост продолжает раз в retry_s, пока его не
        остановили, — аватар возвращается сам, как только VTS снова
        отвечает. Раньше мост сдавался через 21 секунду и до конца
        запуска работал без лица (живой прогон 2026-11-29 20:07).
        Отозванный доступ — не временная беда: получив отказ, мост
        попытки прекращает."""
        delays = list(self._reconnect_delays)
        warned = False
        while True:
            await asyncio.sleep(delays.pop(0) if delays else self._retry_s)
            try:
                await self._client.connect()
                await self._client.authenticate()
                info = await self._hands.ensure_parameters(self._client)
            except VtubeStudioAuthDenied as exc:
                with contextlib.suppress(Exception):
                    await self._client.close(hurry=True)
                await self._emit_event(
                    "AvatarDisconnected", reason="access denied",
                    error=str(exc)[:200])
                print(json.dumps({
                    "event": "AvatarWarning",
                    "reason": ("VTube Studio denied Neuro access; the "
                               "avatar stays off"),
                    "error": str(exc)[:120],
                }, ensure_ascii=False), flush=True)
                return
            except VtubeStudioError as exc:
                # Неудачная попытка могла оставить сокет открытым: без
                # close() следующая попытка уходила бы в тот же молчащий
                # канал вместо нового подключения. А без hurry каждая
                # попытка ждала бы ответа на прощание от зависшего VTS.
                with contextlib.suppress(Exception):
                    await self._client.close(hurry=True)
                if not delays and not warned:
                    warned = True
                    print(json.dumps({
                        "event": "AvatarWarning",
                        "reason": (f"VTube Studio did not come back "
                                   f"after {len(self._reconnect_delays)} "
                                   f"attempts; trying again every "
                                   f"{self._retry_s:.0f}s"),
                        "error": str(exc)[:120],
                    }, ensure_ascii=False), flush=True)
                continue
            self._sync_parameters(info)
            self._slow = 0
            self._last_sent_at = self._clock()
            self._running = True
            self._reconnect_task = None
            self._task = asyncio.create_task(
                self._tick(), name="avatar_tick")
            await self._emit_event(
                "AvatarConnected",
                model=str(info.get("modelName") or ""),
                parameters=sorted(self._available),
                reason="reconnected",
            )
            return

    def _channel_lost(self, reason: str) -> None:
        """Читатель увидел разрыв: не ждать следующего кадра (в покое
        это до idle_refresh_s), а чинить канал сейчас. Задача, а не
        прямой вызов: close() внутри _drop отменяет читателя, а читатель
        ещё не вышел из своего finally — сам себя он отменить не может."""
        asyncio.create_task(
            self._drop(VtubeStudioUnavailable(
                f"VTube Studio dropped the channel: {reason}")),
            name="avatar_drop")

    async def stop(self) -> None:
        """Погасить аватар; ошибки не выходят наружу."""
        was_running = self._running
        self._running = False
        self._lids_closed_until = None
        _precise_timer(False)
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        reconnect, self._reconnect_task = self._reconnect_task, None
        if reconnect is not None and not reconnect.done():
            reconnect.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await reconnect
        if was_running:
            with contextlib.suppress(Exception):
                await self._client.inject_parameters(
                    parameter_frame(AvatarMood.CALM, self._available))
        # Клиент закрывается и после неудачного start: соединение могло
        # открыться до ошибки аутентификации.
        with contextlib.suppress(Exception):
            await self._client.close()
        if was_running:
            await self._emit_event("AvatarDisconnected", reason="stopped")

    async def _on_event(self, event: Event) -> None:
        if not self._running:
            return
        if event.type == COMMAND_EVENT_TYPE:
            await self._apply_command(event)
            return
        if event.type == "AvatarGestureCommand":
            payload = event.payload if isinstance(event.payload, dict) else {}
            self._hands.trigger(str(payload.get("gesture") or ""))
            return
        if event.type == "AvatarLidsCommand":
            payload = event.payload if isinstance(event.payload, dict) else {}
            self._lids_closed_until = (
                self._clock() + self._lids_hold_s
                if payload.get("closed") is True else None)
            return
        if event.type == "PublicThought":
            payload = event.payload if isinstance(event.payload, dict) else {}
            if payload.get("scenario") == "chat":
                # В переписке лицо — её воля (маркеры), а не автоматика:
                # авто-интерес на каждую мысль топил её собственные
                # эмоции (живой прогон 2026-11-28: 18 авто-интересов
                # против 10 её команд за разговор).
                return
        if event.type not in REACTION_EVENT_TYPES:
            return
        frustration, curiosity = self._emotions()
        mood = self._controller.note(
            event.type,
            now=event.timestamp,
            frustration=frustration,
            curiosity=curiosity,
        )
        if mood is not None:
            await self._emit_event(
                "AvatarMoodChanged", mood=mood.value, trigger=event.type)

    async def _apply_command(self, event: Event) -> None:
        """Маркер из реплики Нейро: её воля над лицом — без приоритетов
        и кулдауна, поверх автоматических реакций. Держится дольше
        обычных реакций: её эмоции должны успеть увидеть. Маркер покоя
        ([спокойно], [нормально] — «закрой рот») возвращает лицо в норму
        сразу."""
        payload = event.payload if isinstance(event.payload, dict) else {}
        mood_name = str(payload.get("mood") or "")
        try:
            mood = AvatarMood(mood_name)
        except ValueError:
            return
        # Эмоция показывает глаза: закрытые по маркеру веки открываются.
        self._lids_closed_until = None
        changed = self._controller.force(mood, now=event.timestamp,
                                         hold_s=4.5)
        await self._emit_event(
            "AvatarMoodChanged", mood=changed.value, trigger="command")

    def _emotions(self) -> tuple[float, float]:
        if self._emotion_state is None:
            return 0.0, 0.5
        state = self._emotion_state()
        if isinstance(state, Mapping):
            return (float(state.get("frustration") or 0.0),
                    float(state.get("curiosity") or 0.5))
        return (float(getattr(state, "frustration", 0.0)),
                float(getattr(state, "curiosity", 0.5)))

    async def _tick(self) -> None:
        """Кадры идут по расписанию, а не «пауза после ответа»: опоздания
        не копятся и не разгоняют мост, темп держится ровным. Время
        берётся с точных часов (perf_counter): обычные часы Windows
        тикают лишь раз в 15,6 мс, и шаг перехода вышел бы ступенчатым."""
        try:
            next_at = time.perf_counter() + self._tick_s
            last_at = next_at
            while self._running:
                delay = next_at - time.perf_counter()
                await asyncio.sleep(delay if delay > 0 else 0)
                if not self._running:
                    return
                precise = time.perf_counter()
                # Опоздание (VTS лагал) не нагоняется пачкой кадров.
                next_at = max(next_at + self._tick_s, precise)
                elapsed, last_at = precise - last_at, precise
                now = self._clock()
                mood = self._controller.current(now)
                hands_values = self._hands.frame()
                if self._available:
                    self._frame = blend_frame(
                        self._frame,
                        parameter_frame(mood, self._available),
                        min(1.0, elapsed / self._transition_s)
                        if self._transition_s > 0 else 1.0,
                    )
                values = dict(self._frame)
                values.update(hands_values)
                # Живая в покое: микродвижения едут тем же кадром, что и
                # лицо, — только те, что модель умеет слышать.
                alive = False
                if self._life is not None:
                    for parameter_id, value in self._life.frame(precise).items():
                        if parameter_id not in self._available:
                            continue
                        if parameter_id in LIDS and parameter_id in self._frame:
                            # Моргание во время эмоции закрывает глаза от
                            # её ширины (прищур остаётся прищуром), а не
                            # распахивает их на краях огибающей.
                            value = round(self._frame[parameter_id] * value, 3)
                        values[parameter_id] = value
                        alive = True
                lids_shut = self._lids_closed_until is not None
                if lids_shut:
                    if now >= self._lids_closed_until:
                        self._lids_closed_until = None
                        lids_shut = False
                    else:
                        for lid in LIDS:
                            if lid in self._available:
                                values[lid] = 0.0
                if not values:
                    continue
                if (not hands_values and not alive and not lids_shut
                        and mood is AvatarMood.CALM and self._at_rest()):
                    # Мост без микродвижений (idle_life=False или модель
                    # не слышит ни одного их параметра) в покое молчит и
                    # раз в idle_refresh_s напоминает о себе спокойным
                    # кадром — у VTS всегда есть свежая инъекция.
                    # Визуально это ничего не меняет: там и так
                    # нейтраль. (Обрывы «в паузах между репликами»
                    # 2026-11-28 были не от молчания: пинги VTS
                    # приходили, пока ввод замораживал цикл.) Во время
                    # жеста рук пауза не работает: кадры рук должны
                    # идти каждый тик, пока жест жив.
                    if now - self._last_sent_at < self._idle_refresh_s:
                        continue
                try:
                    await self._client.inject_parameters(values)
                    self._slow = 0
                    self._last_sent_at = now
                except VtubeStudioTimeout as exc:
                    # VTS занят (например, модель Нейро ест видеокарту):
                    # один медленный ответ — не смерть канала, рвём
                    # только после нескольких подряд.
                    self._slow += 1
                    if self._slow >= self._max_slow:
                        await self._drop(exc)
                        return
                    if self._slow == 1:
                        print(json.dumps({
                            "event": "AvatarWarning",
                            "reason": "VTube Studio is slow to answer; "
                                      "keeping the avatar",
                            "error": str(exc)[:120],
                        }, ensure_ascii=False), flush=True)
                except VtubeStudioApiError as exc:
                    # VTS ответил отказом — канал жив, рвать его нечего.
                    self._last_sent_at = now
                    await self._refused(exc)
                except VtubeStudioError as exc:
                    await self._drop(exc)
                    return
        except asyncio.CancelledError:
            raise

    async def _refused(self, exc: VtubeStudioApiError) -> None:
        """VTS жив, но отказал кадру. Раньше любой такой отказ рвал
        канал и запускал переподключение, а оно тут не лечит: пока
        другой плагин держит параметр (ошибка 454 — только один плагин
        может двигать параметр, см. ErrorID.cs в репозитории VTS), мост
        переподключался бы каждые три секунды. Теперь канал живёт, а
        отказ не назойлив: не чаще раза в refusal_quiet_s мост либо
        молчит, либо предупреждает. Пропавший параметр (453 — например,
        сменили модель) — повод перечитать список параметров."""
        now = self._clock()
        if now - self._last_refusal_at < self._refusal_quiet_s:
            return
        self._last_refusal_at = now
        if exc.error_id == PARAMETER_MISSING:
            with contextlib.suppress(VtubeStudioError):
                info = await self._hands.ensure_parameters(self._client)
                self._sync_parameters(info)
            return
        print(json.dumps({
            "event": "AvatarWarning",
            "reason": ("VTube Studio refused the frame; keeping the "
                       "channel (another plugin may hold a parameter)"),
            "error": str(exc)[:160],
        }, ensure_ascii=False), flush=True)

    def _at_rest(self) -> bool:
        calm = parameter_frame(AvatarMood.CALM, self._available)
        return all(
            abs(self._frame.get(parameter_id, value) - value)
            < _NEUTRAL_EPSILON
            for parameter_id, value in calm.items())

    async def _drop(self, exc: Exception) -> None:
        """Соединение потеряно: выключить мост, сказать об этом один раз
        и молча попробовать переподключиться."""
        if not self._running:
            return
        self._running = False
        with contextlib.suppress(Exception):
            await self._client.close(hurry=True)
        print(json.dumps({
            "event": "AvatarDisconnected",
            "error": str(exc)[:200],
        }, ensure_ascii=False), flush=True)
        await self._emit_event(
            "AvatarDisconnected", reason="connection lost",
            error=str(exc)[:200])
        if self._reconnect_delays and self._reconnect_task is None:
            self._reconnect_task = asyncio.create_task(
                self._reconnect(), name="avatar_reconnect")

    async def _emit_event(self, event_type: str, **payload: Any) -> None:
        if self._emit_fn is None:
            return
        try:
            result = self._emit_fn(new_event(
                event_type, payload=payload, priority=Priority.P3_CHAT))
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            # Журнал мог закрыться вместе с процессом — это не повод
            # ронять сценарий из-за аватара.
            print(json.dumps({
                "event": "EmitFailed",
                "of": event_type,
                "error": str(exc)[:120],
            }, ensure_ascii=False), flush=True)
