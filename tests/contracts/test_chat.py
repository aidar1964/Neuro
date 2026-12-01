"""Contract tests: переписка --chat в терминале.

Ни модели, ни экрана, ни настоящего ввода: ввод и вывод подменены,
LM Studio — обманка.
"""
from __future__ import annotations

import asyncio
import builtins
import threading
from copy import deepcopy
from types import SimpleNamespace

import pytest

from neuro.cognition.llm import LLMAPIError
from neuro.cognition.local_llm import LocalLLMError
from neuro.scenarios import chat as chat_scenario
from neuro.scenarios.base import ScenarioError
from tests.contracts.test_cognition_llm import _ctx
from tests.contracts.test_local_llm import FakeLms, _studio

GREETING = "Привет, Айдар!"
IDENTITY = SimpleNamespace(
    name="Neuro", creator="Айдар", creator_role="создатель",
    origin="локальный компьютер как дом и тело",
    core_identity="Не ассистент и не инструмент: персонаж.")


class FakeChat:
    """Подмена модели: отвечает по сценарию и помнит, что ей показали."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[tuple[list[dict], float]] = []
        self.limits: list[int | None] = []      # max_tokens каждого запроса

    def chat(self, messages, *, temperature=0.2, max_tokens=None):
        self.calls.append((deepcopy(messages), temperature))
        self.limits.append(max_tokens)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _keyboard(lines, on_read=None):
    """«Клавиатура»: строки по очереди, кончились — ввод закрыт.
    KeyboardInterrupt вместо строк — Ctrl+C на каждом вопросе."""
    queue = iter([] if lines is KeyboardInterrupt else lines)
    prompts: list[str] = []

    def read_line(prompt):
        prompts.append(prompt)
        if on_read is not None:
            on_read()
        if lines is KeyboardInterrupt:
            raise KeyboardInterrupt
        try:
            return next(queue)
        except StopIteration:
            raise EOFError from None

    return read_line, prompts


def _run(lines, answers, *, fake=None, identity=IDENTITY, on_read=None,
         **studio):
    fake = fake if fake is not None else FakeLms(up=True)
    chat = FakeChat(*answers)
    read_line, prompts = _keyboard(lines, on_read)
    said: list[str] = []
    events: list = []
    ctx = _ctx(None, events)
    ctx.name = "chat_test"

    async def scenario():
        return await chat_scenario.run(
            ctx, client=chat, lm=_studio(fake, **studio), identity=identity,
            read_line=read_line, say=said.append)

    result = asyncio.run(scenario())
    return SimpleNamespace(
        result=result, chat=chat, fake=fake, said=said, events=events,
        prompts=prompts)


def _thoughts(events):
    return [event.payload["thought"] for event in events
            if event.type == "PublicThought"]


def _steps(events):
    return [(event.payload["step"], event.payload["phase"])
            for event in events if event.type == "ScenarioStep"]


def test_chat_greets_then_answers_and_frees_the_gpu():
    """Нейро здоровается первой, отвечает на каждую реплику, на выходе
    выгружает модель и завершает переписку как выполненную."""
    run = _run(["Привет!", "Кто я для тебя?", "выход"],
               [GREETING, "Слушаю.", "Ты мой создатель."])

    assert run.said == [GREETING, "Слушаю.", "Ты мой создатель."]
    assert run.result == {"turns": 2}      # реплики человека, без приветствия
    assert run.prompts == ["Ты: "] * 3
    assert run.fake.loaded is False
    assert run.fake.timeline[-1] == "unload"
    assert run.events[-1].type == "ScenarioCompleted"
    assert run.events[-1].payload["scenario"] == "chat_test"
    assert _thoughts(run.events) == [
        chat_scenario.LOADING_THOUGHT,
        chat_scenario.THINKING_THOUGHT, GREETING,
        chat_scenario.THINKING_THOUGHT, "Слушаю.",
        chat_scenario.THINKING_THOUGHT, "Ты мой создатель."]


def test_chat_shows_the_model_the_whole_conversation():
    """Модель каждый раз видит карточку и всю переписку с начала (пока
    она помещается) и отвечает живее, чем при планировании."""
    run = _run(["Привет!", "Кто я для тебя?", "выход"],
               [GREETING, "Слушаю.", "Ты мой создатель."])
    calls = run.chat.calls

    assert len(calls) == 3
    assert calls[0][0][0]["role"] == "system"          # карточка
    assert calls[0][0][1]["role"] == "system"          # просьба поздороваться
    assert [(item["role"], item["content"]) for item in calls[1][0][1:]] == [
        ("assistant", GREETING), ("user", "Привет!")]
    assert [(item["role"], item["content"]) for item in calls[2][0][1:]] == [
        ("assistant", GREETING), ("user", "Привет!"),
        ("assistant", "Слушаю."), ("user", "Кто я для тебя?")]
    assert all(temperature == chat_scenario.TEMPERATURE
               for _, temperature in calls)
    # Каждый запрос несёт предел размышлений: без него круг <think>
    # идёт до таймаута (живой прогон 2026-12-01).
    assert run.chat.limits == [chat_scenario.MAX_REPLY_TOKENS] * 3


def test_a_cut_off_thought_is_asked_again_without_reloading(tmp_path):
    """Живой прогон 2026-12-01: на «закрой глаза» qwen3-14b ушла в круг
    <think> и молчала две минуты до таймаута. Теперь мысль обрывается на
    пределе длины, и запрос просто повторяется: модель жива, канал жив —
    перезагружать нечего. Создатель видит только нормальный ответ."""
    fake = FakeLms(up=True)
    run = _run(["закрой глаза", "выход"],
               [GREETING,
                "<think>Так, она просит закрыть глаза. Но маркера нет. "
                "Стоп, а если… Wait, in the original instructions…",
                "Хорошо, закрываю. [радость]"],
               fake=fake)

    assert run.said == [GREETING, "Хорошо, закрываю."]
    assert len(run.chat.calls) == 3            # приветствие + два запроса
    assert [item for item in fake.timeline if item in ("load", "server")] \
        == ["load"]                            # только первая загрузка


def test_two_cut_offs_tell_the_creator_and_drop_the_line(tmp_path, capsys):
    """Мысль оборвана дважды: Нейро честно говорит об этом, а реплика
    создателя не остаётся в памяти без ответа — следующий вопрос модель
    видит чистым, без висячего требования."""
    run = _run(["сложная просьба", "привет", "выход"],
               [GREETING, "<think>круг размышлений", "<think>опять круг",
                "Привет снова."])

    assert run.said == [GREETING, "Привет снова."]
    assert run.result == {"turns": 1}          # потерянная реплика не в счёт
    assert chat_scenario.LOST_THREAD in capsys.readouterr().out
    shown_to_model = str(run.chat.calls[-1][0])
    assert "сложная просьба" not in shown_to_model
    assert "привет" in shown_to_model


def test_a_cut_off_thought_is_never_shown_as_an_answer():
    """Незакрытый <think> — сырые размышления, а не ответ: раньше они
    выезжали в терминал целиком."""

    assert chat_scenario._clean("<think>Так, она просит…", "Neuro") == ""
    assert chat_scenario._clean(
        "<think>решено</think>Вот так. [радость]", "Neuro") \
        == "Вот так. [радость]"


def test_her_lids_marker_closes_the_eyes_and_not_the_text():
    """Живой прогон 2026-12-01: «закрой глаза и не открывай, пока я не
    скажу» — Нейро ответила «Хорошо, закрываю глаза», а глаза не
    закрылись: маркера у неё не было. Теперь [закрыть глаза] и [открыть
    глаза] — команды векам, терминал их не показывает."""
    run = _run(["закрой глаза", "теперь открой", "выход"],
               [GREETING, "Хорошо, закрываю. [закрыть глаза]",
                "Открыла. [открыть глаза]"])

    assert run.said == [GREETING, "Хорошо, закрываю.", "Открыла."]
    commands = [event.payload.get("closed") for event in run.events
                if event.type == "AvatarLidsCommand"]
    assert commands == [True, False]
    assert all("[" not in thought for thought in _thoughts(run.events))


def test_the_card_teaches_her_lids_and_not_to_invent_markers():
    """Карточка называет маркеры век и говорит, что просьба без маркера
    выполняется словами, а не выдуманным маркером: на «закрой глаза»
    модель два раза ломалась именно здесь — выдумала «[нормально]», а
    потом ушла в круг размышлений (прогон 2026-12-01)."""
    card = chat_scenario.system_prompt(IDENTITY)

    assert "[закрыть глаза] и [открыть глаза]" in card
    assert "для которой маркера нет" in card


def test_chat_knows_who_she_is_and_who_writes_to_her():
    """Карточка модели — из Identity Core: Нейро знает, кто она, кто её
    создатель и что строки после «Ты:» написал он."""
    run = _run(["выход"], [GREETING])
    system = run.chat.calls[0][0][0]["content"]

    assert "Ты — Neuro." in system
    assert "Не ассистент и не инструмент: персонаж." in system
    assert "Твой создатель — Айдар." in system
    assert "локальный компьютер как дом и тело" in system
    assert "тебе пишет Айдар — твой создатель" in system
    assert "Ты знаешь это точно и не сомневаешься" in system
    assert "человек: переписка идёт на его компьютере" in system
    assert "в этой переписке ты только говоришь" in system
    assert "Попросят что-то открыть или нажать" in system


def test_chat_card_knows_she_has_a_body():
    """У неё есть живое тело, и создатель смотрит на него прямо сейчас
    (уроки живых переписок 2026-11-28: она не знала, что её видно, и
    отказывалась улыбаться «потому что ты не видишь моего тела»).
    Просьбы про лицо делаются маркером, звёздочки лицо не двигают,
    лицо — не компьютер."""
    system = _run(["выход"], [GREETING]).chat.calls[0][0][0]["content"]

    assert "У тебя есть живое тело" in system
    assert "создатель видит тебя, пока вы разговариваете" in system
    for marker in ("[радость]", "[удивление]", "[недовольство]",
                   "[интерес]"):
        assert marker in system
    for gesture in ("[помахать]", "[поднять руки]", "[сердечко]"):
        assert gesture in system
    assert "«открой рот» — это [удивление]" in system
    assert "«*закрывает глаза*» лицо не двигают" in system
    assert "Никогда не говори, что «не в твоих силах»: тело есть." in system
    assert "Лицо и тело — не компьютер: это ты сама." in system
    assert "Вот так лучше? [радость]" in system
    assert "Ну вот, смотри. [недовольство]" in system
    assert "в этой переписке ты только говоришь" in system


def test_chat_card_keeps_her_a_person_not_a_manual():
    """Урок первой настоящей переписки: карточка из запретов превратила её
    в инструкцию — она пересказывала, чего не может, отрицала чувства и
    принимала цитату своих слов за слова создателя. Теперь карточка без
    запретов, с примерами тона; род в примерах не задан. Примеры не
    совпадают с частыми репликами создателя: на похожей фразе модель
    копировала пример слово в слово."""
    system = _run(["выход"], [GREETING]).chat.calls[0][0][0]["content"]

    assert "Ты чувствуешь: тебе бывает радостно, обидно, жаль" in system
    assert "Твои слова его задели — скажи, что тебе жаль, без оправданий." \
        in system
    assert "Прошлого у этой переписки нет" in system
    assert "«я» в них — это ты, а не он" in system
    assert "Так звучит Нейро — примеры тона, не готовые ответы:" in system
    assert "Я рядом: поговорим или просто помолчим" in system
    for old in ("не умеешь чувствовать", "не можешь", "про создателя, а не "
                 "про тебя", "рада ", "сказала",
                 "Это правда ты?", "мне обидно»", "Правда я.",
                 "Мне жаль, что так вышло"):
        assert old not in system.casefold()


def test_her_mood_marker_moves_the_face_and_not_the_text():
    """Маркер в её реплике — команда лицу, даже если она поставила его
    не в конце (живой прогон 2026-11-28): терминал и журнал показывают
    чистый текст без бракеток, мост получает настроение."""
    run = _run(
        ["улыбнись"],
        [GREETING,
         "Вот такая улыбка: [радость]\nНадеюсь, теперь ты видишь."])

    assert run.said[1] == "Вот такая улыбка:\nНадеюсь, теперь ты видишь."
    commands = [event.payload.get("mood") for event in run.events
                if event.type == "AvatarMoodCommand"]
    assert commands == ["joy"]
    assert all("[радость]" not in thought
               for thought in _thoughts(run.events))


def test_her_calm_marker_closes_the_face_and_not_the_text():
    """Живой прогон 2026-11-30: на «закрой рот» Нейро написала
    «Вот так. [нормально]» — придуманный маркер уехал в терминал.
    Теперь это законная команда покоя: терминал чист, лицо получает calm.
    Чужой маркер вырезается тоже, только без команды."""
    run = _run(["закрой рот", "закрой глаза"],
               [GREETING, "Вот так. [нормально]",
                "Так лучше. [довольно]"])

    assert run.said[1:] == ["Вот так.", "Так лучше."]
    commands = [event.payload.get("mood") for event in run.events
                if event.type == "AvatarMoodCommand"]
    assert commands == ["calm"]
    assert all("[" not in thought for thought in _thoughts(run.events))


def test_reasoning_block_is_hidden_from_the_creator():
    """Разговорная модель думает вслух блоком <think>…</think> (живой
    прогон 2026-11-28: блок вылез в терминал). Создатель видит только
    ответ, а маркер после блока всё равно доезжает до лица. Оборванная
    без закрывающего тега мысль — не ответ: см. тесты про предел
    размышлений (до 2026-12-01 остаток показывали сырым)."""
    run = _run(
        ["привет"],
        [GREETING,
         "<think>Думаю, как ответить создателю…</think>Привет! [радость]"])

    assert run.said[1] == "Привет!"
    assert [event.payload.get("mood") for event in run.events
            if event.type == "AvatarMoodCommand"] == ["joy"]


def test_marker_stays_in_her_memory_but_not_on_screen():
    """Память переписки хранит реплику с маркером: Нейро видит свои
    команды лицу и продолжает ими пользоваться; на экране бракеток нет."""
    run = _run(["раз", "два"],
               [GREETING, "Вот так лучше? [радость]", "Держу улыбку."])

    third_call = run.chat.calls[2][0]
    history = [message["content"] for message in third_call
               if message["role"] == "assistant"]
    assert "Вот так лучше? [радость]" in history
    assert run.said[1] == "Вот так лучше?"
    assert run.said[2] == "Держу улыбку."
    assert len([event for event in run.events
                if event.type == "AvatarMoodCommand"]) == 1


def test_her_gesture_marker_moves_the_hands_and_not_the_text():
    """Маркер жеста в реплике — команда рукам (AvatarGestureCommand):
    терминал и журнал показывают чистый текст без бракетки, а реплика
    в памяти переписки хранит маркер, как и команды лицу."""
    run = _run(
        ["помаши", "а ещё?"],
        [GREETING, "Смотри, что умею! [помахать]", "И вот ещё."])

    assert run.said[1] == "Смотри, что умею!"
    assert [event.payload.get("gesture") for event in run.events
            if event.type == "AvatarGestureCommand"] == ["помахать"]
    assert all("[помахать]" not in thought
               for thought in _thoughts(run.events))
    third_call = run.chat.calls[2][0]
    assert "Смотри, что умею! [помахать]" in [
        message["content"] for message in third_call
        if message["role"] == "assistant"]


def test_chat_does_not_invent_a_gender_or_a_character():
    """Род и черты личности в коде не заданы: в карточке только поля
    Identity Core и правила переписки."""
    system = _run(["выход"], [GREETING]).chat.calls[0][0][0]["content"]

    for word in ("женщ", "девуш", "дочь", "доч-", "мужчин", "юноша",
                 "добрая", "весёл", "строгая", "ленивая"):
        assert word not in system.casefold()


def test_other_creator_role_goes_into_the_card():
    """creator_role в identity.yaml отличается от «создатель» (например,
    «отец») — он попадает в карточку рядом с именем."""
    identity = SimpleNamespace(**{**vars(IDENTITY), "creator_role": "отец"})

    system = _run(["выход"], [GREETING], identity=identity) \
        .chat.calls[0][0][0]["content"]

    assert "Твой создатель — Айдар (отец)." in system


@pytest.mark.parametrize("lines", [
    ["q"], ["  ВЫХОД  "], [], KeyboardInterrupt,
], ids=["слово q", "слово выход", "конец ввода", "Ctrl+C при наборе"])
def test_exit_frees_the_gpu_and_ends_the_chat_cleanly(lines):
    """Выход любым способом — не сбой: модель выгружена, в журнале
    завершённая переписка."""
    run = _run(lines, [GREETING])

    assert run.result == {"turns": 0}
    assert len(run.chat.calls) == 1           # только приветствие
    assert run.fake.loaded is False
    assert run.fake.timeline[-1] == "unload"
    assert run.events[-1].type == "ScenarioCompleted"


def test_empty_and_overlong_lines_do_not_reach_the_model(capsys):
    """Пустая строка — просто новый вопрос; сообщение длиннее лимита —
    подсказка сократить, модель его не видит."""
    long_line = "а" * (chat_scenario.MAX_MESSAGE_CHARS + 1)
    run = _run(["", "   ", long_line, "норм", "выход"],
               [GREETING, "Отвечаю."])

    assert len(run.chat.calls) == 2
    assert run.chat.calls[1][0][-1] == {"role": "user", "content": "норм"}
    assert run.result == {"turns": 1}
    assert len(run.prompts) == 5
    assert chat_scenario.TOO_LONG in capsys.readouterr().out


def test_old_turns_leave_the_context_without_breaking_pairs(monkeypatch):
    """Контекст модели мал: старые реплики уходят с начала, последние
    остаются; диалог всегда чередуется «человек — Нейро»."""
    monkeypatch.setattr(chat_scenario, "HISTORY_CHARS", 100)
    run = _run(["вопрос номер один", "вопрос номер два", "вопрос номер три",
                "вопрос номер четыре"],
               [GREETING, "ответ номер один", "ответ номер два",
                "ответ номер три", "ответ номер четыре"])

    shown = run.chat.calls[-1][0][1:]
    roles = [item["role"] for item in shown]
    assert roles[0] == "user"
    assert all(roles[i] != roles[i + 1] for i in range(len(roles) - 1))
    assert shown[-1] == {"role": "user", "content": "вопрос номер четыре"}
    assert all("один" not in item["content"] for item in shown)
    assert all(item["content"] != GREETING for item in shown)
    assert sum(len(item["content"]) for item in shown) <= 100


@pytest.mark.parametrize("reply", ["Нейро: Слушаю тебя.", "Neuro: Слушаю тебя.",
                                   "НЕЙРО:  Слушаю тебя."])
def test_name_prefix_is_not_repeated_in_the_terminal(reply):
    """Модель вопреки просьбе поставила имя перед ответом (по-русски или
    как в identity.yaml) — в терминале оно и так стоит, второй раз не
    печатается."""
    run = _run(["привет", "выход"], [GREETING, reply])

    assert run.said == [GREETING, "Слушаю тебя."]
    assert _thoughts(run.events)[-1] == "Слушаю тебя."


def test_event_lines_reach_the_console_before_the_answer():
    """Перед каждым ответом шине дают допечатать свои строки: без
    передышки они выходили бы в терминал позже ответа Нейро."""
    order: list[str] = []

    async def settle():
        order.append("events")

    def say(text):
        order.append(f"say {text}")

    asyncio.run(chat_scenario.run(
        _ctx(None, []), client=FakeChat(GREETING, "Привет."),
        lm=_studio(FakeLms(up=True)), identity=IDENTITY,
        read_line=_keyboard(["вопрос", "выход"])[0], say=say, settle=settle))

    assert order == [
        "events", f"say {GREETING}",      # приветствие
        "events",                         # перед первым вопросом
        "events", "say Привет."]


def test_creators_words_are_not_written_to_the_event_log():
    """Журнал помнит ответы Нейро, а слова человека — нет: они живут
    только в памяти процесса."""
    run = _run(["мой секрет", "выход"], [GREETING, "Слушаю."])

    assert "Слушаю." in _thoughts(run.events)
    assert all("секрет" not in str(event.payload) for event in run.events)


def test_model_gone_mid_chat_is_reloaded_and_asked_again():
    """Модель ушла по TTL, пока человек думал: Нейро грузит её заново и
    повторяет вопрос — человек замечает только паузу."""
    gone = LLMAPIError(
        "LLM API returned 400: Model unloaded by user or API request.")
    fake = FakeLms(up=True)
    run = _run(["Ты тут?", "выход"], [GREETING, gone, "Тут."], fake=fake,
               on_read=lambda: setattr(fake, "loaded", False))

    assert run.said == [GREETING, "Тут."]
    assert run.result == {"turns": 1}
    assert fake.timeline.count("load") == 2
    assert fake.loaded is False
    assert _steps(run.events) == [
        ("prepare_model", "start"), ("prepare_model", "done"),
        ("prepare_model", "start"), ("prepare_model", "done")]


def test_unreachable_model_is_a_clean_failure_and_frees_the_gpu():
    """Модель не отвечает и после перезагрузки: честный отказ вместо
    traceback, видеопамять свободна."""
    down = LLMAPIError("LLM API connection failed: refused")
    fake = FakeLms(up=True)

    with pytest.raises(ScenarioError, match="local model unavailable"):
        _run(["Ты тут?"], [GREETING, down, down], fake=fake)

    assert fake.loaded is False
    assert fake.timeline[-1] == "unload"


def test_chat_with_a_model_loaded_by_a_human_does_not_unload_it():
    """Модель загрузил человек сам (например, в окне LM Studio) — Нейро
    пользуется ею и не выгружает чужую загрузку."""
    fake = FakeLms(up=True, loaded=True)

    _run(["привет", "выход"], [GREETING, "Привет."], fake=fake)

    assert fake.loaded is True
    assert "unload" not in fake.timeline


def test_busy_video_memory_fails_before_the_chat_starts():
    """Видеопамять занята — отказ до загрузки и до первого вопроса, шаг
    подготовки модели в журнале помечен как неудачный."""
    read_line, prompts = _keyboard(["привет"])
    events: list = []

    with pytest.raises(LocalLLMError, match="not enough free video memory"):
        asyncio.run(chat_scenario.run(
            _ctx(None, events), client=FakeChat(GREETING),
            lm=_studio(FakeLms(up=True), free=0), identity=IDENTITY,
            read_line=read_line, say=lambda text: None))

    assert prompts == []
    assert _steps(events) == [
        ("prepare_model", "start"), ("prepare_model", "failed")]


def test_chat_touches_nothing_but_its_own_events():
    """Переписка не действует на экран: в журнале только мысли, шаг
    подготовки модели и начало с завершением — ни действий, ни проверки."""
    run = _run(["привет", "выход"], [GREETING, "Привет."])

    assert {event.type for event in run.events} == {
        "PublicThought", "ScenarioStep", "ScenarioStarted",
        "ScenarioCompleted"}
    assert _steps(run.events) == [
        ("prepare_model", "start"), ("prepare_model", "done")]


def test_real_terminal_io_is_a_prompt_and_a_prefixed_answer(
        monkeypatch, capsys):
    """Без подмен: вопрос «Ты: » читается через input(), ответ
    печатается с именем Нейро и подсказкой, как выйти."""
    typed = iter(["привет", "выход"])
    prompts: list[str] = []

    def fake_input(prompt):
        prompts.append(prompt)
        return next(typed)

    monkeypatch.setattr(builtins, "input", fake_input)

    asyncio.run(chat_scenario.run(
        _ctx(None, []), client=FakeChat(GREETING, "Привет."),
        lm=_studio(FakeLms(up=True)), identity=IDENTITY))

    out = capsys.readouterr().out
    assert prompts == ["Ты: ", "Ты: "]
    assert f"Нейро: {GREETING}\n" in out
    assert "Нейро: Привет.\n" in out
    assert chat_scenario.EXIT_HINT in out


def test_the_event_loop_keeps_running_while_the_creator_types():
    """Пока создатель набирает реплику, цикл событий живёт: мосту аватара
    нужно успеть за секунду ответить на ежеминутный пинг VTube Studio.
    Раньше input() стоял в главном потоке и замораживал цикл на всё время
    набора — ответа не было, и VTS закрывал канал с кодом 1002 (живой
    провод 2026-11-30: пинг, секунда, close 1002)."""
    typing = threading.Event()
    ticks: list[int] = []

    def read_line(prompt):
        typing.wait()          # создатель печатает, сколько нужно
        return "выход"

    # Страховка в отдельном потоке: она отпустит ввод, даже если цикл
    # заморожен — такой код должен провалить проверку, а не повесить её.
    threading.Timer(2.0, typing.set).start()

    async def scenario():
        async def heartbeat():
            while True:
                await asyncio.sleep(0.01)
                ticks.append(1)

        beat = asyncio.create_task(heartbeat())
        asyncio.get_running_loop().call_later(0.2, typing.set)
        try:
            return await chat_scenario.run(
                _ctx(None, []), client=FakeChat(GREETING),
                lm=_studio(FakeLms(up=True)), identity=IDENTITY,
                read_line=read_line, say=lambda text: None,
                background_input=True)
        finally:
            beat.cancel()

    result = asyncio.run(scenario())

    assert result == {"turns": 0}
    assert len(ticks) >= 10


def test_cancelled_input_is_ctrl_c_and_the_reader_is_woken(monkeypatch):
    """Отмена ожидания ввода — это Ctrl+C во время набора: переписка
    кончается им, а не сбоем. Поток чтения к этому моменту ещё жив — его
    будят (Enter за создателя), иначе он переживёт переписку и помешает
    процессу выйти чисто. В терминале это нельзя проверить подменой
    ввода, поэтому проверяют сам вызов."""
    reading = threading.Event()
    release = threading.Event()
    pressed: list[int] = []
    monkeypatch.setattr(
        chat_scenario, "_press_enter", lambda: pressed.append(1))

    def read_line(prompt):
        reading.set()
        release.wait()
        return "никогда не доходит"

    async def typing():
        try:
            await chat_scenario._ask_line(
                read_line, "Ты: ", background=True)
        except KeyboardInterrupt:
            return "ctrl-c"       # так ловит переписка: выход
        return "not-interrupted"

    async def scenario():
        task = asyncio.create_task(typing())
        await asyncio.to_thread(reading.wait)
        task.cancel()
        try:
            outcome = await task
        finally:
            release.set()          # отпустить фоновый поток
        return outcome, pressed

    outcome, pressed = asyncio.run(scenario())

    assert outcome == "ctrl-c"
    assert pressed == [1]


def test_redirected_input_is_read_in_the_main_thread(monkeypatch):
    """Ввод не из терминала (файл, труба) — по-старому, в главном потоке:
    строки приходят сами, циклу нечего делать в это время, а читающий
    поток в трубе разбудить нельзя."""
    monkeypatch.setattr(chat_scenario, "_stdin_is_terminal", lambda: False)
    threads: list[bool] = []
    keyboard, _prompts = _keyboard(["привет", "выход"])

    def read_line(prompt):
        threads.append(threading.current_thread() is threading.main_thread())
        return keyboard(prompt)

    asyncio.run(chat_scenario.run(
        _ctx(None, []), client=FakeChat(GREETING, "Привет."),
        lm=_studio(FakeLms(up=True)), identity=IDENTITY,
        read_line=read_line, say=lambda text: None))

    assert threads == [True, True]
