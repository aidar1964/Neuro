"""neuro.avatar.vtube_studio — клиент публичного API VTube Studio (§24).

Только локальный канал: `ws://127.0.0.1:3431` по умолчанию, удалённый
хост или `wss://` — отказ ДО подключения (аватар не имеет права ходить
в сеть). Порт этой машины — 3431: у самого VTube Studio стандартный
8001, но здесь API настроен на 3431 (слова создателя 2026-12-01:
менять адрес флагом надоело); другой адрес — флагом --vts-url. Плагин аутентифицируется один раз: VTS показывает человеку
попап «Allow», токен сохраняется в data/avatar/ и переиспользуется
между запусками. Токен никогда не попадает в лог или текст ошибки.

API: https://github.com/DenchiSoft/VTubeStudio — `apiName`
VTubeStudioPublicAPI, версия 1.0, текстовые JSON-сообщения.
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from neuro.avatar.websocket import (
    WebSocket,
    WebSocketClosed,
    WebSocketError,
    open_websocket,
)

API_NAME = "VTubeStudioPublicAPI"
API_VERSION = "1.0"
DEFAULT_PORT = 3431
DEFAULT_URL = f"ws://127.0.0.1:{DEFAULT_PORT}"
PLUGIN_NAME = "Neuro"
PLUGIN_DEVELOPER = "AI_VTUBER"
TOKEN_FILE_NAME = "vtube_studio_token.json"
ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
AUTH_DENIED_ERROR_ID = 50
# InjectDataParamNameNotFound — параметра нет в загруженной модели
# (например, сменили модель). Коды — Files/ErrorID.cs в репозитории VTS.
PARAMETER_MISSING = 453


class VtubeStudioError(RuntimeError):
    """Аватар не может говорить с VTube Studio."""


class VtubeStudioUnavailable(VtubeStudioError):
    """Соединение не открылось, оборвалось или не ответило вовремя."""


class VtubeStudioTimeout(VtubeStudioUnavailable):
    """VTS не ответил вовремя. Соединение может быть живым: пока модель
    Нейро ест видеокарту, VTube Studio рендерит с просадками (живой
    прогон 2026-11-28) — таймаут ещё не повод рвать канал."""


class VtubeStudioApiError(VtubeStudioError):
    """VTS вернул APIError."""

    def __init__(self, error_id: int, message: str) -> None:
        super().__init__(f"VTube Studio API error {error_id}: {message}")
        self.error_id = error_id
        self.message = message


class VtubeStudioAuthDenied(VtubeStudioApiError):
    """Человек отклонил доступ плагина (или отозвал токен)."""


@dataclass(frozen=True)
class AuthResult:
    vts_version: str
    token_created: bool


def parse_local_url(url: str) -> tuple[str, int, str]:
    """ws://-адрес только для localhost; всё остальное — ValueError."""
    parsed = urlparse(url)
    if parsed.scheme != "ws":
        raise ValueError(
            f"VTube Studio API speaks plain ws:// (e.g. "
            f"{DEFAULT_URL}), not wss:// or http://")
    host = parsed.hostname or ""
    if host not in ALLOWED_HOSTS:
        raise ValueError(
            "VTube Studio API is local only: use 127.0.0.1, localhost "
            "or [::1]")
    try:
        port = parsed.port or DEFAULT_PORT
    except ValueError:
        raise ValueError(f"invalid port in VTube Studio URL: {url!r}") \
            from None
    if not 1 <= port <= 65535:
        raise ValueError(f"invalid port in VTube Studio URL: {url!r}")
    return host, port, parsed.path or "/"


class TokenStore:
    """Токен плагина: data/avatar/vtube_studio_token.json, 0600 где можно."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> str | None:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        token = payload.get("token") if isinstance(payload, dict) else None
        return token if isinstance(token, str) and token else None

    def save(self, token: str, *, plugin_name: str,
             plugin_developer: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "plugin_name": plugin_name,
            "plugin_developer": plugin_developer,
            "token": token,
        }
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(temp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass


class VtubeStudioClient:
    """Запрос-ответ к локальному API VTS; один канал, один плагин.
    Сторож-задача держит канал в паузах между репликами: раздаёт
    ответы ждущим запросам; живость канала — инъекции моста.

    О разрыве клиент сообщает сразу (on_disconnect), а не при
    следующем запросе: спокойный мост молчит до 15 с и иначе так же
    долго не знал бы, что канал уже мёртв."""

    def __init__(
        self,
        url: str = DEFAULT_URL,
        *,
        token_path: Path | None = None,
        plugin_name: str = PLUGIN_NAME,
        plugin_developer: str = PLUGIN_DEVELOPER,
        request_timeout: float = 3.0,
        approval_timeout: float = 120.0,
        injection_timeout: float = 8.0,
        connect_timeout: float = 10.0,
    ) -> None:
        self.url = url
        self._host, self._port, self._path = parse_local_url(url)
        self.plugin_name = plugin_name
        self.plugin_developer = plugin_developer
        self._tokens = TokenStore(token_path) if token_path is not None else None
        self._request_timeout = request_timeout
        self._approval_timeout = approval_timeout
        self._injection_timeout = injection_timeout
        # Handshake щедрее запроса: три секунды на подключение — это
        # время одного запроса, а VTS, который стартует или занят
        # отрисовкой, может ответить позже; это не значит, что его нет.
        self._connect_timeout = connect_timeout
        self._ids = itertools.count(1)
        self._lock = asyncio.Lock()
        self._ws: WebSocket | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self._reader_task: asyncio.Task | None = None
        self._on_disconnect: Callable[[str], None] | None = None

    @property
    def connected(self) -> bool:
        """Канал жив: сокет открыт и его читатель стоит на приёме."""
        return (self._ws is not None and not self._ws.closed
                and self._reader_task is not None
                and not self._reader_task.done())

    @property
    def on_disconnect(self) -> Callable[[str], None] | None:
        """Кого позвать, когда читатель увидел разрыв канала."""
        return self._on_disconnect

    @on_disconnect.setter
    def on_disconnect(self, callback: Callable[[str], None] | None) -> None:
        self._on_disconnect = callback

    async def connect(self) -> None:
        if self.connected:
            return
        # Остатки прежнего канала — недочитанные ответы, его читатель —
        # не должны мешать новому: следующий запрос идёт в чистый сокет.
        await self.close()
        try:
            self._ws = await open_websocket(
                self._host, self._port, self._path,
                timeout=self._connect_timeout)
        except WebSocketError as exc:
            raise VtubeStudioUnavailable(
                f"VTube Studio API is not reachable at {self.url}: {exc}; "
                "is VTube Studio running with 'Allow Plugin API access'?") \
                from None
        self._reader_task = asyncio.create_task(
            self._serve_socket(), name="vts_reader")

    async def _serve_socket(self) -> None:
        """Сторож канала: читает кадры и раздаёт ответы ждущим запросам
        по requestID, даже когда Нейро молчит. Пингов не посылает: VTS
        сам пингует плагин раз в минуту и закрывает канал кодом 1002,
        если ответа не было секунду (живой провод 2026-11-30), — на его
        пинги отвечает библиотека, пока цикл событий жив. Что бы ни
        случилось, ждущие запросы будят ошибкой.

        Разрыв (close-кадр, обрыв TCP, кривой кадр) читатель видит
        сразу — и сразу зовёт on_disconnect. Штатное закрытие
        (close() отменяет эту задачу) разрывом не считается. Из
        читателя нельзя звать close(): он отменил бы сам себя."""
        ws = self._ws
        reason = "websocket closed"
        lost = False
        try:
            while True:
                raw = await ws.recv_text()
                message = json.loads(raw)
                if not isinstance(message, dict):
                    continue  # валидный JSON, но не конверт API
                future = self._pending.get(str(message.get("requestID")))
                if future is not None and not future.done():
                    future.set_result(message)
        except (WebSocketError, ConnectionError, OSError,
                json.JSONDecodeError) as exc:
            reason = str(exc)
            lost = True
        finally:
            self._fail_pending(reason)
            if lost and ws is self._ws and self._on_disconnect is not None:
                try:
                    self._on_disconnect(reason)
                except Exception:
                    pass

    def _fail_pending(self, reason: str) -> None:
        """Канал умер: разбудить ждущие запросы честной ошибкой."""
        for future in self._pending.values():
            if not future.done():
                future.set_exception(WebSocketClosed(reason))
        self._pending.clear()

    async def close(self, *, hurry: bool = False) -> None:
        """Закрыть канал. hurry — не ждать вежливого прощания с VTS:
        так закрывают канал, который и так потерян."""
        task, self._reader_task = self._reader_task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        ws, self._ws = self._ws, None
        if ws is not None:
            await ws.close(timeout=0.3 if hurry else None)
        self._fail_pending("websocket closed")

    async def __aenter__(self) -> "VtubeStudioClient":
        await self.connect()
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.close()

    async def request(
        self,
        message_type: str,
        data: dict | None = None,
        *,
        timeout: float | None = None,
    ) -> dict:
        """Один запрос → одно совпавшее по requestID сообщение."""
        if self._ws is None:
            raise VtubeStudioUnavailable("not connected to VTube Studio")
        request_id = f"neuro-{next(self._ids)}"
        envelope = {
            "apiName": API_NAME,
            "apiVersion": API_VERSION,
            "requestID": request_id,
            "messageType": message_type,
        }
        if data is not None:
            envelope["data"] = data
        deadline_seconds = timeout or self._request_timeout

        async with self._lock:
            try:
                loop = asyncio.get_running_loop()
                future: asyncio.Future = loop.create_future()
                self._pending[request_id] = future
                try:
                    await self._ws.send_text(json.dumps(envelope))
                    message = await asyncio.wait_for(
                        future, timeout=deadline_seconds)
                finally:
                    self._pending.pop(request_id, None)
                if message.get("messageType") == "APIError":
                    payload = message.get("data") or {}
                    error_id = payload.get("errorID", 0)
                    text = payload.get("message", "")
                    if error_id == AUTH_DENIED_ERROR_ID:
                        raise VtubeStudioAuthDenied(
                            int(error_id), str(text))
                    raise VtubeStudioApiError(int(error_id), str(text))
                result = message.get("data")
                return result if isinstance(result, dict) else {}
            except VtubeStudioApiError:
                raise
            except asyncio.TimeoutError as exc:
                raise VtubeStudioTimeout(
                    f"VTube Studio did not answer {message_type} within "
                    f"{deadline_seconds:.1f}s") from exc
            except (WebSocketError, ConnectionError, OSError) as exc:
                raise VtubeStudioUnavailable(
                    f"VTube Studio did not answer {message_type}: {exc}") \
                    from None

    async def api_state(self) -> dict:
        return await self.request("APIStateRequest")

    async def authenticate(self) -> AuthResult:
        """Токен из хранилища или новый (один попап «Allow» в VTS)."""
        state = await self.api_state()
        if state.get("active") is False:
            raise VtubeStudioUnavailable(
                "VTube Studio API is disabled; enable 'Allow Plugin API "
                "access' in VTube Studio settings")
        version = str(state.get("vTubeStudioVersion") or "")
        if state.get("currentSessionAuthenticated"):
            return AuthResult(version, token_created=False)

        token = self._tokens.load() if self._tokens is not None else None
        if token:
            try:
                data = await self.request("AuthenticationRequest", {
                    "pluginName": self.plugin_name,
                    "pluginDeveloper": self.plugin_developer,
                    "authenticationToken": token,
                })
            except VtubeStudioApiError:
                data = {}
            if data.get("authenticated"):
                return AuthResult(version, token_created=False)

        token = await self._request_new_token()
        data = await self.request("AuthenticationRequest", {
            "pluginName": self.plugin_name,
            "pluginDeveloper": self.plugin_developer,
            "authenticationToken": token,
        })
        if not data.get("authenticated"):
            raise VtubeStudioUnavailable(
                "VTube Studio refused the fresh plugin token")
        return AuthResult(version, token_created=True)

    async def _request_new_token(self) -> str:
        data = await self.request(
            "AuthenticationTokenRequest",
            {
                "pluginName": self.plugin_name,
                "pluginDeveloper": self.plugin_developer,
            },
            timeout=self._approval_timeout,
        )
        token = data.get("authenticationToken")
        if not isinstance(token, str) or not token:
            raise VtubeStudioUnavailable(
                "VTube Studio approved the plugin but sent no token")
        if self._tokens is not None:
            self._tokens.save(
                token,
                plugin_name=self.plugin_name,
                plugin_developer=self.plugin_developer)
        return token

    async def input_parameters(self) -> dict:
        return await self.request("InputParameterListRequest")

    async def inject_parameters(
        self,
        values: dict[str, float],
        *,
        mode: str = "set",
        face_found: bool = True,
        timeout: float | None = None,
    ) -> dict:
        """Отдать значения параметров; VTS держит их, пока шлём ≥ 1 раза/с.
        Свои таймаут — щедрее обычного: VTS тупит, когда видеокарта
        занята моделью Нейро, и это не повод рвать канал."""
        if mode not in ("set", "add"):
            raise ValueError("mode must be 'set' or 'add'")
        parameter_values = [
            {"id": parameter_id, "value": float(value)}
            for parameter_id, value in sorted(values.items())
        ]
        return await self.request("InjectParameterDataRequest", {
            "faceFound": bool(face_found),
            "mode": mode,
            "parameterValues": parameter_values,
        }, timeout=self._injection_timeout if timeout is None else timeout)
