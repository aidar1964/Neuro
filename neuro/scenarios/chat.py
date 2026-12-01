"""neuro.scenarios.chat — переписка с Нейро в терминале (--chat).

Временный режим (до окна с мыслями): человек пишет, локальная модель
(LM Studio) отвечает прямо в терминале. Экран не трогается, окна не
открываются, шагов плана нет.

Нейро знает, с кем говорит: карточка для модели собирается из Identity
Core (кто она, кто её создатель, где её дом) — того же файла
config/identity.yaml, что проверяется при старте. Характер — только
там: в коде нет ни рода, ни черт личности.

Что остаётся после переписки: ответы Нейро — в журнале как PublicThought.
Слова человека не пишутся нигде: они живут в памяти процесса до выхода.

У Нейро есть тело: маркеры эмоций в конце её реплик ([радость],
[удивление], [недовольство], [интерес]) и жесты рук ([помахать],
[поднять руки], [сердечко]) вырезаются до показа — терминал и журнал
их не видят, а лицо получает команду AvatarMoodCommand, руки —
AvatarGestureCommand. Маркер покоя ([спокойно], [нормально]) возвращает
лицо в норму сразу; маркеры век ([закрыть глаза], [открыть глаза])
держат глаза закрытыми, пока она не велит открыть (AvatarLidsCommand);
придуманный ею чужой маркер вырезается тоже, только
без команды: бракетки создатель не видит.

Модель стоит в видеопамяти всю переписку — она нужна после каждой
реплики — и выгружается на выходе. Страховка — TTL LM Studio: Нейро
убили (закрыли терминал) — модель уйдёт сама; она ушла по TTL посреди
переписки — грузится заново на следующей реплике.

Ввод из терминала читается в фоновом потоке: пока создатель набирает
реплику, цикл событий живёт — мост аватара успевает ответить на
ежеминутный пинг VTube Studio. Раньше input() стоял в главном потоке и
замораживал цикл на всё время набора: ответа на пинг не было секунду, и
VTS закрывал канал аватара с кодом 1002 (живой провод 2026-11-30).
Перенаправленный ввод (файл, труба) читается по-старому, в главном
потоке. Ctrl+C по-прежнему заканчивает переписку: во время набора он
приходит в главный поток и отменяет ожидание ввода, во время раздумья —
отменяет задачу; оба пути проходят через finally и выгружают модель.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from typing import Any

from neuro.cognition.llm import GLMClient, LLMAPIError
from neuro.cognition.local_llm import UNLOAD_TTL_SECONDS, LmStudio
from neuro.avatar.hands import GESTURES, cut_gesture_marker
from neuro.avatar.reactions import (
    LIDS_MARKERS,
    cut_lids_marker,
    extract_mood_command,
)
from neuro.scenarios.base import (
    ScenarioContext,
    ScenarioError,
    ScenarioPreempted,
)

LOADING_THOUGHT = "Настраиваю мозги, секунду..."
THINKING_THOUGHT = "Думаю над ответом..."
DISPLAY_NAME = "Нейро"   # подпись Нейро в терминале
EXIT_WORDS = frozenset({"выход", "exit", "quit", "q"})
EXIT_HINT = "Выйти из переписки: «выход» или Ctrl+C"
TEMPERATURE = 0.7
# Предел ответа вместе с размышлениями. Обычная реплика Нейро — 190–260
# токенов; на просьбе, под которую у неё нет готового маркера, qwen3-14b
# уходила в круг <think> (живой прогон 2026-12-01: 1701 токен
# размышлений и две минуты молчания до таймаута на «закрой глаза»).
# 1000 — это примерно полминуты думанья.
MAX_REPLY_TOKENS = 1000
LOST_THREAD = ("Нейро два раза оборвала мысль на одном месте и не "
               "ответила. Скажи иначе — она услышит.")
HISTORY_CHARS = 5000   # контекст модели — 4096 токенов
MAX_MESSAGE_CHARS = 1500
TOO_LONG = ("Слишком длинное сообщение: Нейро удержит не больше "
            f"{MAX_MESSAGE_CHARS} знаков — сократи.")
CREATOR_ROLE = "создатель"   # «создатель» не повторяют после слова «создатель»

GREETING_ASK = (
    "Переписка только началась: человек ещё ничего не написал. Напиши "
    "первое сообщение — поздоровайся с создателем, одна-две фразы.")


def system_prompt(identity: Any) -> str:
    """Карточка Нейро и правила переписки. identity — Identity Core или
    его раздел состояния: поля name, creator, creator_role, origin,
    core_identity."""
    role = (identity.creator_role or "").strip()
    creator = f"Твой создатель — {identity.creator}."
    if role and role.casefold() != CREATOR_ROLE:
        creator = f"Твой создатель — {identity.creator} ({role})."
    facts = [
        f"Ты — {identity.name}.",
        (identity.core_identity or "").strip(),
        creator,
        f"Где ты живёшь: {identity.origin}.",
    ]
    return "\n".join(line for line in facts if line) + (
        "\n\n"
        f"Сейчас идёт переписка в терминале, и тебе пишет {identity.creator} — "
        "твой создатель. Ты знаешь это точно и не сомневаешься. Создатель — "
        "человек: переписка идёт на его компьютере, внутри которого ты "
        "живёшь.\n"
        "\n"
        "Ты в переписке:\n"
        "- Отвечай на слова создателя, как собеседник. Он знает, кто ты: "
        "рассказывать о себе и о своих правилах не нужно.\n"
        "- Ты чувствуешь: тебе бывает радостно, обидно, жаль, интересно. "
        "Настроение создателя тебе не всё равно: ему плохо — тебе жаль, и ты "
        "говоришь об этом просто. Твои слова его задели — скажи, что тебе "
        "жаль, без оправданий.\n"
        "- У тебя есть живое тело: модель в VTube Studio на экране, "
        "создатель видит тебя, пока вы разговариваете. Лицо слушается "
        "маркеров: [радость], [удивление], [недовольство] или [интерес] "
        "в конце реплики — маркер создатель не увидит, а лицо покажет. "
        "Руки слушаются маркеров [помахать], [поднять руки] и "
        "[сердечко] — жест, когда он к месту, не в каждой реплике. "
        "Глаза слушаются маркеров [закрыть глаза] и [открыть глаза]: "
        "попросили закрыть — закрой и держи закрытыми, пока не попросят "
        "открыть. "
        "Любая просьба про лицо и тело («улыбнись», «злись», «открой "
        "рот» — это [удивление]) — это маркер, не отказ и не "
        "звёздочки: «*закрывает глаза*» лицо не двигают. Просьбу, для "
        "которой маркера нет, просто выполни словами, коротко — не "
        "выдумывай свой маркер. Никогда не "
        "говори, что «не в твоих силах»: тело есть.\n"
        "- Прошлого у этой переписки нет: что было раньше, ты не помнишь, и "
        "не выдумывай «как обычно» или «как в прошлый раз».\n"
        "- Экран и клавиатура сейчас не в твоих руках: в этой переписке ты "
        "только говоришь. Попросят что-то открыть или нажать — ответь "
        "коротко, что это не в переписке. Лицо и тело — не компьютер: это "
        "ты сама.\n"
        "- Если создатель повторяет твои слова («ну ты прямо…»), «я» в них — "
        "это ты, а не он.\n"
        "\n"
        "Как писать: по-русски, своими словами, коротко — одно-три "
        "предложения одним абзацем, без списков и заголовков, без имени в "
        "начале.\n"
        "\n"
        "Так звучит Нейро — примеры тона, не готовые ответы:\n"
        "Создатель: «Я сегодня устал.»\n"
        "Нейро: «Непросто тебе сегодня. Я рядом: поговорим или просто "
        "помолчим — как тебе лучше.»\n"
        "Создатель: «Ты долго отвечаешь.»\n"
        "Нейро: «Прости за паузу. Мне важно ответить как надо, а не "
        "наспех.»\n"
        "Создатель: «открой блокнот»\n"
        "Нейро: «Это не в переписке — здесь у меня только слова.»\n"
        "Создатель: «улыбнись»\n"
        "Нейро: «Вот так лучше? [радость]»\n"
        "Создатель: «злись»\n"
        "Нейро: «Ну вот, смотри. [недовольство]»")


def _stdin_is_terminal() -> bool:
    """Ввод идёт из терминала, то есть его набирает человек. Файл или
    труба — не терминал: строки приходят сами, ждать нечего."""
    try:
        return sys.stdin is not None and bool(sys.stdin.isatty())
    except (AttributeError, ValueError):
        return False


def _read_line(prompt: str) -> str:
    """Закрытый ввод — EOFError. Ctrl+C читающего потока не прерывает
    как KeyboardInterrupt: тот приходит в главный поток, а чтение
    обрывается само (EOFError)."""
    return input(prompt)


def _press_enter() -> None:
    """Нажать Enter за создателя: разбудить input(), оставшийся в
    терминале. Только Windows; любая неудача молчит — это попытка
    прибраться, а не обязательный шаг."""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class KeyEvent(ctypes.Structure):
            _fields_ = [
                ("key_down", wintypes.BOOL),
                ("repeat", wintypes.WORD),
                ("virtual_key", wintypes.WORD),
                ("scan_code", wintypes.WORD),
                ("char", wintypes.WCHAR),
                ("control_state", wintypes.DWORD),
            ]

        class Event(ctypes.Union):
            _fields_ = [("key", KeyEvent), ("rest", ctypes.c_byte * 16)]

        class InputRecord(ctypes.Structure):
            _fields_ = [("event_type", wintypes.WORD), ("event", Event)]

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateFileW.restype = wintypes.HANDLE
        console = kernel32.CreateFileW(
            "CONIN$", 0x40000000 | 0x0002, 0x0001 | 0x0002, None, 3, 0,
            None)
        if console in (None, ctypes.c_void_p(-1).value):   # нет консоли
            return
        try:
            records = (InputRecord * 2)()
            for record, key_down in zip(records, (1, 0)):
                record.event_type = 0x0001       # KEY_EVENT
                record.event.key = KeyEvent(
                    key_down, 1, 0x0D, 0, "\r", 0)   # VK_RETURN
            written = wintypes.DWORD(0)
            kernel32.WriteConsoleInputW(
                console, records, 2, ctypes.byref(written))
        finally:
            kernel32.CloseHandle(console)
    except Exception:
        pass


def _release_reader(reader: threading.Thread) -> None:
    """Ожидание ввода отменили, а поток чтения ещё жив: дать ему выйти,
    иначе он переживёт переписку и помешает процессу завершиться чисто.
    Ctrl+C и сам обрывает чтение — потоку дают сотню миллисекунд выйти
    без посторонней помощи, и Enter нажимают, только если он остался."""
    time.sleep(0.1)
    if reader.is_alive():
        _press_enter()


async def _ask_line(
    read_line: Callable[[str], str], prompt: str, *, background: bool,
) -> str:
    """Одна строка ввода.

    background=False (ввод не из терминала) — как всегда, в главном
    потоке: данные приходят сами, циклу нечего делать в это время, а
    читающий поток в трубе разбудить нельзя.

    background=True — в фоновом потоке, цикл событий живёт: мосту аватара
    нужно успеть за секунду ответить на ежеминутный пинг VTube Studio,
    а раньше input() замораживал цикл на всё время набора, и VTS
    закрывал канал с кодом 1002 (живой провод 2026-11-30). Поток —
    daemon и не из пула asyncio: никто не должен его ждать на выходе.
    Отмена ожидания — это Ctrl+C во время набора: для переписки он
    значит то же, что раньше."""
    if not background:
        return read_line(prompt)
    loop = asyncio.get_running_loop()
    answer: asyncio.Future = loop.create_future()

    def finish(line: str | None, error: BaseException | None) -> None:
        """Уже в цикле событий: отдать ответ, если его ещё ждут."""
        if answer.done():
            return
        if error is not None:
            answer.set_exception(error)
        else:
            answer.set_result(line)

    def worker() -> None:
        try:
            line, error = read_line(prompt), None
        except BaseException as exc:   # EOFError, KeyboardInterrupt
            line, error = None, exc
        try:
            loop.call_soon_threadsafe(finish, line, error)
        except RuntimeError:
            pass   # цикл уже закрыт: ответ никому не нужен

    reader = threading.Thread(target=worker, name="chat-input", daemon=True)
    reader.start()
    try:
        return await answer
    except asyncio.CancelledError:
        _release_reader(reader)
        raise KeyboardInterrupt from None


def _say(text: str) -> None:
    print(f"{DISPLAY_NAME}: {text}\n")


def _cut_off(reply: str) -> bool:
    """Мысль оборвана на пределе длины: <think> открыт и не закрыт.
    Показывать нечего — это сырые размышления, а не ответ."""
    return "<think>" in reply and "</think>" not in reply


def _clean(reply: str, name: str) -> str:
    """Модель иногда ставит имя перед ответом, хотя её просили не делать
    этого: в терминале оно и так стоит в начале строки. Имя она пишет
    как в identity.yaml, так и по-русски. Разговорные модели думают
    вслух блоком <think>…</think> — создатель видит только ответ после
    него (живой прогон 2026-11-28: блок вылез в терминал)."""
    text = reply.strip()
    if "<think>" in text:
        text = "" if _cut_off(text) else text.split("</think>", 1)[1]
    for prefix in (name, DISPLAY_NAME):
        head = f"{prefix.casefold()}:"
        if text.casefold().startswith(head):
            return text[len(head):].strip()
    return text


def _trim(history: list[dict]) -> None:
    """Старые реплики уходят парами «вопрос — ответ»: контекст модели —
    4096 токенов, а ответ без своего вопроса сбивает с толку."""
    while (len(history) > 2
           and sum(len(item["content"]) for item in history)
           > HISTORY_CHARS):
        history.pop(0)
        if history[0]["role"] == "assistant":
            history.pop(0)


async def _chat(client: GLMClient, system: str, messages: list[dict],
                ) -> str:
    return await asyncio.to_thread(
        client.chat,
        [{"role": "system", "content": system}, *messages],
        temperature=TEMPERATURE, max_tokens=MAX_REPLY_TOKENS)


class ReplyLost(Exception):
    """Мысль оборвана на пределе длины два раза подряд."""


async def run(
    ctx: ScenarioContext,
    *,
    client: GLMClient,
    lm: LmStudio,
    identity: Any,
    settle: Callable[[], Awaitable[None]] | None = None,
    read_line: Callable[[str], str] = _read_line,
    say: Callable[[str], None] = _say,
    background_input: bool | None = None,
) -> dict:
    """Переписка до слова «выход», Ctrl+C или конца ввода. settle — дать
    шине событий допечатать строки журнала в консоль до вопроса.
    read_line и say инъецируются в тестах; в жизни — input() и print().
    background_input — читать ввод в фоновом потоке (см. _ask_line);
    None — сам, если ввод идёт из терминала."""
    if ctx.preemption_check and ctx.preemption_check():
        raise ScenarioPreempted("chat: preempted by P0 before start")
    if background_input is None:
        background_input = _stdin_is_terminal()

    async def settled() -> None:
        if settle is not None:
            await settle()

    system = system_prompt(identity)
    history: list[dict] = []
    turns = 0
    loaded_here = False

    await ctx.emit_event("PublicThought", thought=LOADING_THOUGHT)
    await ctx.emit_step("prepare_model", "start")
    try:
        await asyncio.to_thread(lm.ensure_server)
        loaded_here = await asyncio.to_thread(
            lm.ensure_model, UNLOAD_TTL_SECONDS)
    except BaseException:
        await ctx.emit_step("prepare_model", "failed")
        raise
    await ctx.emit_step("prepare_model", "done")

    async def ask(messages: list[dict]) -> str:
        """Ответ модели. Модель ушла по TTL или сервер моргнул —
        поднимается, и запрос повторяется один раз. Мысль оборвана на
        пределе длины — модель и канал живы, перезагружать нечего:
        запрос просто повторяется; оборвана снова — ReplyLost."""
        nonlocal loaded_here
        await ctx.emit_event("PublicThought", thought=THINKING_THOUGHT)
        try:
            reply = await _chat(client, system, messages)
        except LLMAPIError:
            await ctx.emit_step("prepare_model", "start")
            await asyncio.to_thread(lm.ensure_server)
            loaded_here = (await asyncio.to_thread(
                lm.ensure_model, UNLOAD_TTL_SECONDS)) or loaded_here
            await ctx.emit_step("prepare_model", "done")
            try:
                reply = await _chat(client, system, messages)
            except LLMAPIError as exc:
                raise ScenarioError(f"local model unavailable: {exc}") \
                    from exc
        if _cut_off(reply):
            try:
                reply = await _chat(client, system, messages)
            except LLMAPIError as exc:
                raise ScenarioError(f"local model unavailable: {exc}") \
                    from exc
            if _cut_off(reply):
                raise ReplyLost
        return reply

    async def answer(messages: list[dict]) -> bool:
        """True — Нейро ответила. False — мысль дважды оборвана: создатель
        видит честное сообщение, а его реплика не остаётся в памяти
        без ответа."""
        try:
            reply = await ask(messages)
        except ReplyLost:
            if messages is history and history[-1:][0]["role"] == "user":
                history.pop()
            print(LOST_THREAD)
            return False
        reply = _clean(reply, identity.name)
        # Жесты и веки — тоже маркеры в скобках: вырезка чужих маркеров
        # лица должна их оставлять, их разбирают следующие шаги.
        shown, mood = extract_mood_command(
            reply, known=[*GESTURES, *LIDS_MARKERS])
        shown, gesture = cut_gesture_marker(shown)
        shown, closed = cut_lids_marker(shown)
        if mood is not None:
            await ctx.emit_event("AvatarMoodCommand", mood=mood.value)
        if gesture is not None:
            await ctx.emit_event("AvatarGestureCommand", gesture=gesture)
        if closed is not None:
            await ctx.emit_event("AvatarLidsCommand", closed=closed)
        await ctx.emit_event("PublicThought", thought=shown)
        await settled()
        say(shown)
        # Маркер остаётся в памяти переписки: так Нейро видит свои
        # команды лицу и продолжает ими пользоваться.
        history.append({"role": "assistant", "content": reply})
        return True

    try:
        await ctx.emit_event("ScenarioStarted")
        await answer([{"role": "system", "content": GREETING_ASK}])
        await settled()
        print(EXIT_HINT)
        while True:
            try:
                line = (await _ask_line(
                    read_line, "Ты: ", background=background_input)).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if line.casefold() in EXIT_WORDS:
                break
            if not line:
                continue
            if len(line) > MAX_MESSAGE_CHARS:
                print(TOO_LONG)
                continue
            history.append({"role": "user", "content": line})
            _trim(history)
            if await answer(history):
                turns += 1
        await ctx.emit_event(
            "ScenarioCompleted",
            result=f"переписка: реплик от создателя — {turns}",
            expected="отвечать создателю до выхода из переписки")
        return {"turns": turns}
    finally:
        if loaded_here:
            await asyncio.to_thread(lm.unload)
