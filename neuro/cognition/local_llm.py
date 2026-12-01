"""neuro.cognition.local_llm — локальная модель через LM Studio и
«бережный режим» видеокарты (решение создателя 2026-11-24: ПК подвисает,
когда видеокарта на 100%).

Модель живёт на видеокарте только те секунды, пока придумывает план:
Neuro сама грузит её с замеренными настройками и выгружает, как только
план готов. Настройки LM Studio по умолчанию для этого не годятся:
модель целиком на видеокарте (14,2 из 16,4 ГБ — рабочий стол Windows
остаётся на 2 ГБ) и висит в памяти час после запроса.

Замер 2026-11-24 (RTX 4060 Ti 16 ГБ, Qwen3-Coder-30B-A3B, контекст 4096):
  --gpu 1.0: 14204 MiB, 72-76 ток/с, план 7-10 с
  --gpu 0.9: 12939 MiB, 51-52 ток/с, план 10-14 с   <- выбрано
  --gpu 0.8: 11619 MiB, 39-40 ток/с, план 13-19 с
  --gpu 0.7: 10296 MiB, 29 ток/с,   план 18-26 с
0.9 — самый быстрый режим, где видеокарте остаётся свободными 3 ГБ.

Флаг Нейро --gpu задаёт ту же долю (по умолчанию 0.9). Пока рядом с
Нейро живёт VTube Studio — он тоже ест видеопамять, поэтому запускать
с --gpu 0.8.

Спекулятивное декодирование (эксперимент 2026-11-29, закрыт): --chat
пробовал грузить рядом с разговорной моделью черновик qwen3-0.6b.
Живой замер на RTX 4060 Ti (--gpu 0.8): 14.7–18.2 ток/с против
26–29 ток/с без черновика — замедление в полтора раза. Черновик
угадывал всего 37–45% токенов (логи LM Studio), а проверка на этой
видеокарте дороже выигрыша. Вывод: черновика не включаем. Класс
LmStudio умеет draft_model — чтобы повторить опыт на другой паре
или другой карте, если захочется.

Ключа нет и не нужно: LM Studio слушает только 127.0.0.1 и не сверяет
Bearer, клиенту достаточно непустой строки-заглушки.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from urllib import request as urlrequest

from neuro.cognition.llm import GLMClient
from neuro.scenarios.base import ScenarioError

LOCAL_BASE_URL = "http://localhost:1234/v1"
LOCAL_MODEL = "qwen3-coder-30b-a3b-instruct"   # --task: планы и перепланирование
LOCAL_CHAT_MODEL = "qwen3-14b"  # --chat: переписка (unsloth, lms ls 2026-11-28)
LOCAL_CHAT_DRAFT_MODEL = "qwen3-0.6b"  # черновик --chat (та же семья qwen3)
LOCAL_KEY = "local"
CLIENT_TIMEOUT = 120

GPU_OFFLOAD = 0.9
CONTEXT_LENGTH = 4096
MIN_FREE_VRAM_MIB = 2048  # столько остаётся Windows и рабочему столу
# Оценка от размера файла черновика (484 МБ, целиком на видеокарте);
# проверить живьём на первом прогоне.
DRAFT_VRAM_MIB = 1024
# Замер 2026-11-24 (Qwen3-Coder-30B-A3B): MiB модели при каждом --gpu.
# Для разговорной 14B замера нет — оценка от размера файла (9.16 ГБ),
# проверить живьём на первом прогоне.
MEASURED_VRAM_MIB = {
    LOCAL_MODEL: ((1.0, 14204), (0.9, 12939),
                  (0.8, 11619), (0.7, 10296)),
    LOCAL_CHAT_MODEL: ((1.0, 10240), (0.9, 9220),
                       (0.8, 8190), (0.7, 7170)),
}


def model_vram_mib(offload: float, model: str = LOCAL_MODEL) -> int:
    """Аппетит модели при данном --gpu по замеренной таблице: между
    точками — прямая, ниже таблицы — самая экономная точка. Неизвестная
    модель считается по самой прожорливой таблице (лучше честный отказ,
    чем внезапный CUDA-бункер)."""
    table = MEASURED_VRAM_MIB.get(model, MEASURED_VRAM_MIB[LOCAL_MODEL])
    if offload >= table[0][0]:
        return table[0][1]
    for (hi_x, hi_y), (lo_x, lo_y) in zip(table, table[1:]):
        if lo_x <= offload:
            share = (offload - lo_x) / (hi_x - lo_x)
            return int(round(lo_y + share * (hi_y - lo_y)))
    return table[-1][1]
UNLOAD_TTL_SECONDS = 300  # страховка: Neuro убита между загрузкой и выгрузкой

SERVER_START_TIMEOUT = 120.0
SERVER_WAIT_SECONDS = 30.0
MODEL_LOAD_TIMEOUT = 300.0
LMS_TIMEOUT = 60.0


class LocalLLMError(ScenarioError):
    """LM Studio недоступна / видеокарта занята — честный отказ задачи."""


def find_lms() -> Path | None:
    """CLI LM Studio: в PATH или в его стандартной папке."""
    found = shutil.which("lms")
    if found:
        return Path(found)
    default = (Path.home() / ".lmstudio" / "bin"
               / ("lms.exe" if os.name == "nt" else "lms"))
    return default if default.is_file() else None


def vram_free_mib() -> int | None:
    """Свободная видеопамять первой видеокарты NVIDIA; None — nvidia-smi
    нет, проверка пропускается."""
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    line = proc.stdout.decode("utf-8", "replace").splitlines()[0:1]
    if not line:
        return None
    parts = [part.strip() for part in line[0].split(",")]
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        return None
    return int(parts[1]) - int(parts[0])


def _probe(url: str, timeout: float) -> bool:
    try:
        with urlrequest.urlopen(
                urlrequest.Request(
                    url, headers={"Authorization": f"Bearer {LOCAL_KEY}"}),
                timeout=timeout) as response:
            return response.status == 200
    except OSError:  # URLError и HTTPError — её подклассы
        return False


def local_client(model: str = LOCAL_MODEL) -> GLMClient:
    """Клиент локального сервера. Явные аргументы: ни env ZAI_*, ни файл
    ключа — облачный путь не включается. Имя модели в запросе важное:
    без явной загрузки LM Studio подхватит по имени чужие настройки."""
    return GLMClient(key=LOCAL_KEY, base_url=LOCAL_BASE_URL,
                     model=model, timeout=CLIENT_TIMEOUT)


class LmStudio:
    """Управление локальным сервером и моделью через CLI lms. Каждый
    вызов — с таймаутом; любая неполадка — LocalLLMError, не traceback.
    run/http/vram_free инъецируются в тестах."""

    def __init__(self, *, lms_path: Path | None = None,
                 run: Callable = subprocess.run,
                 http: Callable = _probe,
                 vram_free: Callable = vram_free_mib,
                 base_url: str = LOCAL_BASE_URL,
                 model: str = LOCAL_MODEL,
                 gpu_offload: float | None = None,
                 draft_model: str | None = None) -> None:
        self._lms_path = lms_path if lms_path is not None else find_lms()
        self._run = run
        self._http = http
        self._vram_free = vram_free
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.gpu_offload = GPU_OFFLOAD if gpu_offload is None else gpu_offload
        self.draft_model = draft_model

    def _lms(self, *args: str, timeout: float) -> tuple[int, str]:
        if self._lms_path is None:
            raise LocalLLMError(
                "LM Studio CLI (lms) not found: install LM Studio and "
                "its command line tool (lms)")
        try:
            proc = self._run([str(self._lms_path), *args],
                             capture_output=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise LocalLLMError(
                f"lms {' '.join(args[:2])} failed: {exc}") from exc
        raw = (proc.stdout or b"") + (proc.stderr or b"")
        text = (raw.decode("utf-8", "replace") if isinstance(raw, bytes)
                else str(raw))
        return proc.returncode, text

    @staticmethod
    def _tail(text: str) -> str:
        lines = [line.strip() for line in text.splitlines()
                 if line.strip() and "Loading" not in line]
        return " | ".join(lines)[-200:]

    def server_is_up(self) -> bool:
        return bool(self._http(f"{self.base_url}/models", 5.0))

    def ensure_server(self) -> None:
        """Сервер выключен — включить (lms сам будит фоновую службу)."""
        if self.server_is_up():
            return
        code, text = self._lms("server", "start", timeout=SERVER_START_TIMEOUT)
        if code != 0:
            raise LocalLLMError(
                f"LM Studio server did not start: {self._tail(text)}")
        deadline = time.monotonic() + SERVER_WAIT_SECONDS
        while time.monotonic() < deadline:
            if self.server_is_up():
                return
            time.sleep(1)
        raise LocalLLMError(
            f"LM Studio server did not answer within "
            f"{SERVER_WAIT_SECONDS:.0f}s")

    def model_is_loaded(self) -> bool:
        code, text = self._lms("ps", timeout=LMS_TIMEOUT)
        if code != 0:
            raise LocalLLMError(f"lms ps failed: {self._tail(text)}")
        return self.model in text

    def ensure_model(self, ttl_seconds: int = UNLOAD_TTL_SECONDS) -> bool:
        """Модель готова к запросу. True — её загрузила Neuro (значит, ей
        же и выгружать); False — модель уже стояла, например человек
        загрузил её сам: его загрузку не трогаем.

        Грузим всегда явно: без этого LM Studio подхватит модель по
        запросу со своими настройками — целиком на видеокарту и на час.
        """
        if self.model_is_loaded():
            return False
        free = self._vram_free()
        needed = (model_vram_mib(self.gpu_offload, self.model)
                  + (DRAFT_VRAM_MIB if self.draft_model else 0)
                  + MIN_FREE_VRAM_MIB)
        if free is not None and free < needed:
            raise LocalLLMError(
                f"not enough free video memory: {free} MiB free, "
                f"{needed} MiB needed — close a game, another model, or "
                f"try again with a lower --gpu (e.g. --gpu 0.8)")
        load_args = ["load", self.model, "--gpu", str(self.gpu_offload),
                     "-c", str(CONTEXT_LENGTH), "--parallel", "1",
                     "--ttl", str(max(1, int(ttl_seconds))), "-y"]
        if self.draft_model:
            load_args += ["--speculative-draft-simple",
                          "--speculative-draft-model", self.draft_model]
        code, text = self._lms(*load_args, timeout=MODEL_LOAD_TIMEOUT)
        if code != 0:
            raise LocalLLMError(
                f"model {self.model!r} did not load: {self._tail(text)}")
        if not self.model_is_loaded():
            raise LocalLLMError(
                f"LM Studio reported success, but {self.model!r} is "
                f"not loaded")
        return True

    def unload(self) -> None:
        """Лучшее усилие: модель не выгрузилась — задача уже сделана,
        её подберёт TTL."""
        try:
            self._lms("unload", self.model, timeout=LMS_TIMEOUT)
        except LocalLLMError as exc:
            print(json.dumps({
                "event": "LocalModelUnloadFailed",
                "error": str(exc)[:120],
            }, ensure_ascii=False))
