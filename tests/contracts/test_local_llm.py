"""Contract tests: локальная модель через LM Studio и задача --task.

Никаких настоящих lms, LM Studio и видеокарты — всё подменено.
"""
from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from neuro.cognition import local_llm
from neuro.cognition.llm import LLMAPIError
from neuro.cognition.llm_planner import UnsupportedGoal
from neuro.cognition.local_llm import (
    CONTEXT_LENGTH,
    GPU_OFFLOAD,
    MIN_FREE_VRAM_MIB,
    UNLOAD_TTL_SECONDS,
    LocalLLMError,
    LmStudio,
    local_client,
    model_vram_mib,
)
from neuro.scenarios import task as task_scenario
from neuro.scenarios.base import ScenarioError
from tests.contracts.test_cognition_llm import (
    VALID_PLAN_JSON,
    FakeChat,
    _ctx,
)

LMS = Path("lms.exe")
MODEL = local_llm.LOCAL_MODEL
LOAD_COMMAND = ("load", MODEL, "--gpu", str(GPU_OFFLOAD),
                "-c", str(CONTEXT_LENGTH), "--parallel", "1",
                "--ttl", str(UNLOAD_TTL_SECONDS), "-y")
UNLOAD_COMMAND = ("unload", MODEL)
ENOUGH_VRAM = model_vram_mib(GPU_OFFLOAD) + MIN_FREE_VRAM_MIB


class FakeLms:
    """Офлайн-обманка CLI lms: помнит, поднят ли сервер и загружена ли
    модель; имена команд из fail «зависают» (TimeoutExpired)."""

    def __init__(self, *, up: bool = False, loaded: bool = False,
                 fail: tuple[str, ...] = (), timeline: list | None = None):
        self.up = up
        self.loaded = loaded
        self.fail = set(fail)
        self.timeline = timeline if timeline is not None else []
        self.loaded_with: tuple[str, ...] = ()

    def __call__(self, cmd, capture_output, timeout):
        args = tuple(cmd[1:])
        self.timeline.append(args[0])
        if args[0] in self.fail:
            raise subprocess.TimeoutExpired(cmd, timeout)
        if args[0] == "server":
            self.up = True
            out = b"Success! Server is now running on port 1234"
        elif args[0] == "ps":
            out = (f"{MODEL}   IDLE   13.29 GB   4096".encode()
                   if self.loaded else b"No models are currently loaded.")
        elif args[0] == "load":
            self.loaded = True
            self.loaded_with = args
            out = b"Model loaded successfully in 6.05s."
        elif args[0] == "unload":
            self.loaded = False
            out = f'Model "{MODEL}" unloaded.'.encode()
        else:
            out = b""
        return SimpleNamespace(returncode=0, stdout=out, stderr=b"")


def _studio(fake: FakeLms, *, free: int | None = ENOUGH_VRAM,
            answers=None, gpu_offload: float | None = None,
            draft: str | None = None) -> LmStudio:
    return LmStudio(
        lms_path=LMS, run=fake,
        http=(lambda url, timeout: fake.up) if answers is None else answers,
        vram_free=lambda: free, gpu_offload=gpu_offload, draft_model=draft)


# ─── LM Studio: сервер и модель ───

def test_cold_start_loads_the_model_with_measured_settings():
    """Сервер был выключен, модель не в памяти: Neuro будит сервер и
    грузит модель с замеренными настройками — 90% на видеокарте, контекст
    4096, одна задача за раз и выгрузка через 5 минут без дела."""
    fake = FakeLms()

    studio = _studio(fake)
    studio.ensure_server()

    assert studio.ensure_model() is True
    # server → (ps → load → ps): до и после загрузки — вопрос «кто в памяти»
    assert fake.timeline == ["server", "ps", "load", "ps"]
    assert fake.loaded_with == LOAD_COMMAND


def test_running_server_and_loaded_model_are_left_alone():
    """Модель уже стояла (например, человек загрузил её сам): Neuro не
    грузит её повторно и не станет потом выгружать чужую загрузку."""
    fake = FakeLms(up=True, loaded=True)
    studio = _studio(fake)

    studio.ensure_server()
    assert studio.ensure_model() is False
    assert fake.timeline == ["ps"]


def test_busy_video_memory_is_a_clean_refusal():
    """Свободной памяти меньше, чем нужно модели и рабочему столу, —
    задача отказывается честно, ничего не грузя."""
    fake = FakeLms(up=True)
    studio = _studio(fake, free=ENOUGH_VRAM - 1)

    with pytest.raises(LocalLLMError, match="not enough free video memory"):
        studio.ensure_model()
    assert fake.timeline == ["ps"]


def test_enough_video_memory_loads_the_model():
    fake = FakeLms(up=True)
    assert _studio(fake, free=ENOUGH_VRAM).ensure_model() is True
    assert fake.loaded


def test_lower_gpu_reaches_lm_studio_and_the_memory_check():
    """--gpu 0.8 (например, пока открыт VTube Studio): LM Studio грузит
    модель с этой долей, и проверка памяти считает аппетит по замеренной
    таблице для 0.8, а не для 0.9."""
    fake = FakeLms(up=True)
    studio = _studio(fake, gpu_offload=0.8)

    assert studio.ensure_model() is True
    assert studio.gpu_offload == 0.8
    assert fake.loaded_with[fake.loaded_with.index("--gpu") + 1] == "0.8"
    assert model_vram_mib(0.8) == 11619


def test_chat_runs_on_its_own_model():
    """Две модели по режимам (решение создателя 2026-11-28): --task
    держит кодерскую, --chat — разговорную; имена разные и оба имени
    доезжают до клиентов."""
    assert local_llm.LOCAL_CHAT_MODEL != local_llm.LOCAL_MODEL
    assert local_client(local_llm.LOCAL_CHAT_MODEL).model == (
        local_llm.LOCAL_CHAT_MODEL)
    assert local_client().model == local_llm.LOCAL_MODEL


def test_chat_model_has_its_own_memory_budget():
    """Разговорная 14B ест меньше кодерской (оценка от размера файла):
    предпроверка памяти не отказывает ей по цифрам 30B. Неизвестная
    модель считается по кодерской таблице — лучше честный отказ."""
    assert model_vram_mib(0.9) == 12939
    assert model_vram_mib(0.9, local_llm.LOCAL_CHAT_MODEL) == 9220
    assert model_vram_mib(0.9, "какая-то новая модель") == 12939


DRAFT = local_llm.LOCAL_CHAT_DRAFT_MODEL
DRAFT_FLAGS = ("--speculative-draft-simple", "--speculative-draft-model",
               DRAFT)


def test_chat_loads_a_draft_model_for_speculative_decoding():
    """Черновик для спекулятивного декодирования (решение создателя
    2026-11-29): маленькая модель того же семейства грузится рядом с
    разговорной — флаги доезжают до lms load целиком."""
    fake = FakeLms(up=True)
    free_with_draft = (model_vram_mib(GPU_OFFLOAD) + MIN_FREE_VRAM_MIB
                       + local_llm.DRAFT_VRAM_MIB)

    assert _studio(fake, free=free_with_draft,
                   draft=DRAFT).ensure_model() is True

    assert fake.loaded_with[-3:] == DRAFT_FLAGS


def test_no_draft_no_speculative_flags():
    """Без черновика (--task и старые вызовы) — никаких флагов
    спекулятивного декодирования в команде загрузки."""
    fake = FakeLms(up=True)

    assert _studio(fake).ensure_model() is True

    assert not any(arg.startswith("--speculative-draft")
                   for arg in fake.loaded_with)


def test_draft_model_occupies_video_memory_too():
    """Черновик тоже ест видеопамять: на модель и рабочий стол хватает,
    а на черновика нет — честный отказ, а не внезапный CUDA-бункер."""
    tight = model_vram_mib(GPU_OFFLOAD) + MIN_FREE_VRAM_MIB
    fake = FakeLms(up=True)

    with pytest.raises(LocalLLMError, match="not enough free video memory"):
        _studio(fake, free=tight, draft=DRAFT).ensure_model()

    assert _studio(fake, free=tight + local_llm.DRAFT_VRAM_MIB,
                   draft=DRAFT).ensure_model() is True


def test_lower_gpu_lowers_the_memory_bar():
    """Объём памяти, отказавший --gpu 0.9 (замер 12939 MiB + рабочий
    стол), подходит --gpu 0.8: модель на видеокарте меньше."""
    assert model_vram_mib(0.9) == 12939
    tight_for_09 = model_vram_mib(0.9) + MIN_FREE_VRAM_MIB - 1
    fake = FakeLms(up=True)

    with pytest.raises(LocalLLMError, match="not enough free video memory"):
        _studio(fake, free=tight_for_09).ensure_model()

    assert _studio(fake, free=tight_for_09,
                   gpu_offload=0.8).ensure_model() is True


def test_without_nvidia_smi_the_memory_check_is_skipped():
    """nvidia-smi нет (другая видеокарта): проверка памяти пропускается,
    а не падает."""
    fake = FakeLms(up=True)
    assert _studio(fake, free=None).ensure_model() is True


def test_load_failure_is_a_clean_error():
    """lms load не ответил (например, видеокарта занята чем-то другим) —
    LocalLLMError, а не traceback и не молчаливое ожидание."""
    fake = FakeLms(up=True, fail={"load"})

    with pytest.raises(LocalLLMError, match="lms load"):
        _studio(fake).ensure_model()
    assert not fake.loaded


def test_server_start_failure_is_a_clean_error():
    fake = FakeLms(fail={"server"})

    with pytest.raises(LocalLLMError, match="lms server start"):
        _studio(fake).ensure_server()


def test_server_that_never_answers_is_a_clean_error(monkeypatch):
    """lms сказал «сервер запущен», а порт не отвечает — ожидание
    ограничено по времени и кончается честным отказом."""
    monkeypatch.setattr(local_llm, "SERVER_WAIT_SECONDS", 0.0)
    fake = FakeLms()

    with pytest.raises(LocalLLMError, match="did not answer"):
        _studio(fake, answers=lambda url, timeout: False).ensure_server()


def test_missing_lms_is_a_clean_error(monkeypatch):
    monkeypatch.setattr(local_llm, "find_lms", lambda: None)

    with pytest.raises(LocalLLMError, match="lms.*not found"):
        LmStudio(http=lambda url, timeout: False).ensure_server()


def test_unload_failure_never_breaks_a_finished_task(capsys):
    """Выгрузка — лучшее усилие: не получилось — строка в консоль, модель
    подберёт таймер LM Studio, задача уже сделана."""
    fake = FakeLms(up=True, loaded=True, fail={"unload"})

    _studio(fake).unload()

    assert "LocalModelUnloadFailed" in capsys.readouterr().out


def test_vram_free_reads_nvidia_smi(monkeypatch):
    def nvidia_smi(cmd, capture_output, timeout):
        return SimpleNamespace(
            returncode=0, stdout=b"1049, 16380\r\n", stderr=b"")

    monkeypatch.setattr(local_llm.subprocess, "run", nvidia_smi)
    assert local_llm.vram_free_mib() == 16380 - 1049


@pytest.mark.parametrize("stdout", [b"", b"garbage", b"1049, abc"])
def test_vram_free_skips_unreadable_output(monkeypatch, stdout):
    monkeypatch.setattr(local_llm.subprocess, "run", lambda *a, **k:
                        SimpleNamespace(returncode=1, stdout=stdout, stderr=b""))
    assert local_llm.vram_free_mib() is None


def test_local_client_needs_no_key_and_ignores_cloud_env(monkeypatch):
    """Локальный путь не читает ни облачный ключ из env, ни файл ключа:
    облачная модель не включается случайно."""
    monkeypatch.setenv("ZAI_API_KEY", "cloud-secret")
    monkeypatch.setenv("ZAI_BASE_URL", "https://cloud.example")
    monkeypatch.setenv("ZAI_MODEL", "glm-cloud")

    client = local_client()

    assert client.base_url == "http://localhost:1234/v1"
    assert client.model == MODEL
    assert client.key != "cloud-secret"


# ─── Задача --task ───

def _unavailable_chat(messages):
    raise LLMAPIError("LLM API connection failed: boom")


def _run(fake: FakeLms, chat, typer, **kwargs):
    events: list = []
    ctx = _ctx(typer, events)

    async def scenario():
        return await task_scenario.run(
            ctx, "написать привет", client=SimpleNamespace(chat=chat),
            lm=_studio(fake), emit=events.append, eyes="uia", **kwargs)

    return asyncio.run(scenario()), events


def test_task_composes_and_executes_a_plan():
    """Полный путь: модель придумала план, и Нейро его исполнила тем же
    исполнителем, что и готовые сценарии."""
    fake = FakeLms()
    chat = FakeChat(VALID_PLAN_JSON)
    typed: list[str] = []

    result, events = _run(fake, chat, typed.append)

    assert events[-1].type == "ScenarioCompleted"
    assert len(chat.calls) == 1
    # сначала поиск «блокнот», затем сама записка
    assert "".join(typed) == "блокнотПривет!"
    thoughts = [event.payload["thought"] for event in events
                if event.type == "PublicThought"]
    assert thoughts[:2] == [task_scenario.LOADING_THOUGHT,
                            task_scenario.THINKING_THOUGHT]
    steps = [(event.payload["step"], event.payload["phase"])
             for event in events if event.type == "ScenarioStep"]
    assert steps[0] == ("prepare_model", "start")
    assert ("prepare_model", "done") in steps


def test_task_frees_the_gpu_before_the_first_action():
    """Модель выгружена до того, как Нейро начала действовать: видеокарта
    занята только пока она придумывает план."""
    order: list[str] = []
    fake = FakeLms(timeline=order)

    result, events = _run(fake, FakeChat(VALID_PLAN_JSON),
                          order.append)

    assert events[-1].type == "ScenarioCompleted"
    assert not fake.loaded
    # до первого напечатанного символа — только подготовка модели и выгрузка
    assert order[:5] == ["server", "ps", "load", "ps", "unload"]
    assert order[5] == "б"


def test_task_plan_only_touches_nothing(capsys):
    """--plan-only: план напечатан в консоль, ни одного действия, модель
    выгружена."""
    fake = FakeLms()
    typed: list[str] = []

    plan, events = _run(fake, FakeChat(VALID_PLAN_JSON), typed.append,
                        plan_only=True)

    assert [step.id for step in plan.steps] == ["launch", "note", "check"]
    assert typed == []
    assert not fake.loaded
    assert "ScenarioStarted" not in [event.type for event in events]
    printed = capsys.readouterr().out
    assert '"task_plan"' in printed
    assert "verify_text_visible" in printed


def test_task_unreachable_model_is_a_clean_failure_and_frees_the_gpu():
    """Сервер модели не ответил — честный ScenarioFailed (не traceback),
    модель выгружена, Нейро ничего не нажала."""
    fake = FakeLms()
    typed: list[str] = []

    with pytest.raises(ScenarioError, match="local model unavailable") as exc:
        _run(fake, _unavailable_chat, typed.append)

    assert not isinstance(exc.value, LLMAPIError)
    assert not fake.loaded
    assert typed == []


def test_task_refusal_is_honest_and_frees_the_gpu():
    """Модель отказалась — отказ видит человек (ScenarioFailed с её
    причиной), одно обращение к модели, память видеокарты свободна."""
    fake = FakeLms()
    chat = FakeChat('{"error": "unsupported_goal", "why": "лайк"}')

    with pytest.raises(UnsupportedGoal, match="лайк"):
        _run(fake, chat, [].append)

    assert len(chat.calls) == 1
    assert not fake.loaded


def test_task_busy_video_memory_fails_before_any_action():
    fake = FakeLms(up=True)
    typed: list[str] = []
    events: list = []
    ctx = _ctx(typed.append, events)

    async def scenario():
        return await task_scenario.run(
            ctx, "написать привет",
            client=SimpleNamespace(chat=FakeChat(VALID_PLAN_JSON)),
            lm=_studio(fake, free=ENOUGH_VRAM - 1), emit=events.append)

    with pytest.raises(LocalLLMError, match="not enough free video memory"):
        asyncio.run(scenario())

    assert typed == []
    assert fake.timeline == ["ps"]
    assert ("prepare_model", "failed") in [
        (event.payload["step"], event.payload["phase"])
        for event in events if event.type == "ScenarioStep"]


def test_task_keep_model_leaves_it_loaded():
    """--keep-model N: серия задач подряд — модель остаётся в памяти на N
    минут (потом её выгрузит LM Studio), выгрузки после плана нет."""
    fake = FakeLms()

    _run(fake, FakeChat(VALID_PLAN_JSON), [].append, keep_model_minutes=2)

    assert fake.loaded
    assert "unload" not in fake.timeline
    assert fake.loaded_with[-3:-1] == ("--ttl", "120")


def test_task_with_a_model_loaded_by_a_human_does_not_unload_it():
    fake = FakeLms(up=True, loaded=True)

    _run(fake, FakeChat(VALID_PLAN_JSON), [].append)

    assert fake.loaded
    assert "unload" not in fake.timeline
