"""Contract tests: Phase 5 avatar — мост к VTube Studio (§24).

Фейковый VTS — независимая серверная реализация RFC 6455 на stdlib:
handshake, маскированные кадры клиента, JSON-запросы API. Если клиент
ошибётся в маске, длине кадра или handshake, тест это поймает.
Никакого настоящего VTS, экрана и реального data/ — только 127.0.0.1
и tmp_path.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import statistics
import struct
import sys
import threading
import time

import pytest

from neuro.avatar.bridge import AvatarBridge
from neuro.avatar.hands import GESTURES, HAND_PARAMETERS, Hands, cut_gesture_marker
from neuro.avatar.idle import HEAD_AXES, IdleLife, LIDS
from neuro.avatar.reactions import (
    LIDS_MARKERS,
    AvatarMood,
    MoodController,
    blend_frame,
    cut_lids_marker,
    extract_mood_command,
    mood_for_event,
    parameter_frame,
)
from neuro.avatar.vtube_studio import (
    VtubeStudioApiError,
    VtubeStudioAuthDenied,
    VtubeStudioClient,
    VtubeStudioTimeout,
    VtubeStudioUnavailable,
    parse_local_url,
)
from neuro.core.events import (
    Criticality,
    EventBus,
    new_event,
    registered_criticality,
)

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


# ─── Фейковый VTube Studio (независимая серверная сторона) ───


def _accept_key(key: str) -> str:
    return base64.b64encode(
        hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode()


async def _server_handshake(reader, writer) -> bool:
    request = (await reader.readline()).decode("latin-1")
    if "GET" not in request:
        writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
        await writer.drain()
        return False
    headers: dict[str, str] = {}
    while True:
        line = await reader.readline()
        if line in (b"\r\n", b"\n", b""):
            break
        name, _, value = line.decode("latin-1").partition(":")
        headers[name.strip().lower()] = value.strip()
    if headers.get("upgrade", "").lower() != "websocket":
        writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
        await writer.drain()
        return False
    key = headers.get("sec-websocket-key", "")
    writer.write(
        b"HTTP/1.1 101 Switching Protocols\r\n"
        b"Upgrade: websocket\r\n"
        b"Connection: Upgrade\r\n"
        b"Sec-WebSocket-Accept: " + _accept_key(key).encode() + b"\r\n\r\n")
    await writer.drain()
    return True


def _server_frame(opcode: int, payload: bytes) -> bytes:
    length = len(payload)
    header = bytearray([0x80 | opcode])
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header += struct.pack(">H", length)
    else:
        header.append(127)
        header += struct.pack(">Q", length)
    return bytes(header) + payload


async def _read_client_frame(reader, writer) -> tuple[int, bytes] | None:
    first, second = await reader.readexactly(2)
    opcode = first & 0x0F
    masked = bool(second & 0x80)
    length = second & 0x7F
    if length == 126:
        length = struct.unpack(">H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack(">Q", await reader.readexactly(8))[0]
    assert masked, "RFC 6455: client frames must be masked"
    mask = await reader.readexactly(4)
    payload = bytearray(
        await reader.readexactly(length)) if length else bytearray()
    for index in range(len(payload)):
        payload[index] ^= mask[index % 4]
    if opcode == 0x8:
        return None
    return opcode, bytes(payload)


async def _read_client_message(reader, writer,
                               fake: "FakeVTS | None" = None) -> str | None:
    while True:
        frame = await _read_client_frame(reader, writer)
        if frame is None:
            return None
        opcode, payload = frame
        if opcode == 0x9:
            if fake is not None:
                fake.client_pings += 1
            writer.write(_server_frame(0xA, payload))
            await writer.drain()
            continue
        if opcode == 0xA:
            continue
        return payload.decode("utf-8")


class FakeVTS:
    def __init__(
        self,
        *,
        approve: bool = True,
        parameters: list[str] | None = None,
        silent: bool = False,
        close_after_parameters: bool = False,
        ping_after: int = 0,
        stall_injections: int = 0,
        stall_injection_s: float = 0.4,
        close_after_injections: int = 0,
        reject_custom_params: bool = False,
        close_code_after_s: float = 0.0,
        close_code: int = 1002,
        mute_connections: frozenset[int] | set[int] = frozenset(),
        held_parameters: frozenset[str] | set[str] = frozenset(),
    ) -> None:
        self.approve = approve
        self.parameters = parameters or [
            "MouthSmile", "MouthOpen", "BrowLeftY", "BrowRightY", "Brows",
            "FaceAngleX", "EyeOpenLeft", "EyeOpenRight", "FaceAngry",
            "FaceAngleY", "FaceAngleZ", "EyeRightX", "EyeRightY",
        ]
        # Параметры, которые держит другой плагин (лип-синк и т.п.):
        # только один плагин может двигать параметр, VTS отвечает 454.
        self.held_parameters = set(held_parameters)
        self.refusals = 0            # сколько кадров VTS отклонил
        self.silent = silent
        self.close_after_parameters = close_after_parameters
        self.ping_after = ping_after
        self.stall_injections = stall_injections
        self.stall_injection_s = stall_injection_s
        self.close_after_injections = close_after_injections
        # Живой VTS 2026-11-28: через столько секунд после подключения
        # присылает close-кадр с этим кодом и закрывает TCP.
        self.close_code_after_s = close_code_after_s
        self.close_code = close_code
        # Номера подключений (по порядку), на которые VTS отвечает
        # молчанием после handshake — занят (живой прогон 2026-11-29).
        self.mute_connections = set(mute_connections)
        self.tcp_connections = 0
        self._writer = None
        self.injections_toward_close = 0
        # Кастомные параметры, созданные плагином; True — VTS отказывает
        # в создании (лимит плагинов, старая версия).
        self.reject_custom_params = reject_custom_params
        self.custom_parameters: list[str] = []
        self._closer: asyncio.Task | None = None
        self.client_pings = 0
        self.token = "fake-plugin-token-9f2c"
        self.version = "1.30.0"
        self.model_name = "Test Model"
        self.issued_tokens = 0
        self.authenticated = False
        self.requests: list[dict] = []
        self.injections: list[dict] = []
        self.url = ""

    async def handler(self, reader, writer) -> None:
        self.tcp_connections += 1
        connection = self.tcp_connections
        try:
            if self.mute_connections and connection in self.mute_connections:
                # VTS занят: handshake прошёл, на запросы — молчание.
                if not await _server_handshake(reader, writer):
                    return
                # Глух: ни ответа, ни реакции на прощание — так ведёт
                # себя VTS, у которого занят и main thread, и транспорт.
                with contextlib.suppress(Exception):
                    await asyncio.sleep(30)
                return
            if not await _server_handshake(reader, writer):
                return
            self._writer = writer
            if self.close_code_after_s:
                # Ссылку держим: задача без хозяина может уйти с мусором.
                self._closer = asyncio.get_running_loop().create_task(
                    self._close_with_code(writer))
            if self.silent:
                with contextlib.suppress(Exception):
                    await reader.read()
                return
            while True:
                raw = await _read_client_message(reader, writer, self)
                if raw is None:
                    return
                message = json.loads(raw)
                self.requests.append(message)
                await self._reply(writer, message)
                if message.get("messageType") == "InjectParameterDataRequest":
                    # Счётчик общий для всех подключений: канал рвётся
                    # один раз, следующие соединения живут.
                    self.injections_toward_close += 1
                    if (self.close_after_injections
                            and self.injections_toward_close
                            >= self.close_after_injections):
                        # Живой прогон 2026-11-28: VTS рвёт канал посреди
                        # переписки; следующие соединения живут.
                        self.close_after_injections = 0
                        return
                if (self.ping_after
                        and len(self.requests) == self.ping_after):
                    await self._demand_pong(reader, writer)
                if (self.close_after_parameters
                        and message.get("messageType")
                        == "InputParameterListRequest"):
                    return
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def _close_with_code(self, writer) -> None:
        """Через close_code_after_s — close-кадр и закрытый TCP."""
        await asyncio.sleep(self.close_code_after_s)
        await self.drop_channel(self.close_code)

    async def drop_channel(self, code: int = 1002) -> None:
        """VTS рвёт текущий канал: close-кадр с кодом, затем TCP."""
        writer = self._writer
        if writer is None or writer.is_closing():
            return
        writer.write(_server_frame(0x8, struct.pack("!H", code)))
        with contextlib.suppress(Exception):
            await writer.drain()
        writer.close()

    async def _demand_pong(self, reader, writer) -> None:
        """Как живой VTS: пингуем клиента и рвём того, кто молчит.
        Ловит регрессию 2026-11-28 — disconnect посреди переписки, пока
        Нейро думала и канал простаивал."""
        writer.write(_server_frame(0x9, b"vts-keepalive"))
        await writer.drain()
        try:
            frame = await asyncio.wait_for(
                _read_client_frame(reader, writer), timeout=0.3)
        except asyncio.TimeoutError:
            writer.close()
            raise ConnectionError("client did not answer the ping") from None
        if frame is None or frame[0] != 0xA:
            raise ConnectionError("client answered the ping with garbage")

    async def _reply(self, writer, message: dict) -> None:
        message_type = message.get("messageType")
        request_id = message.get("requestID")
        if (message_type == "InjectParameterDataRequest"
                and self.stall_injections > 0):
            # Живой прогон 2026-11-28: VTS отвечает с просадками, когда
            # видеокарта занята моделью Нейро.
            self.stall_injections -= 1
            await asyncio.sleep(self.stall_injection_s)
        if message_type == "APIStateRequest":
            data = {
                "active": True,
                "vTubeStudioVersion": self.version,
                "currentSessionAuthenticated": self.authenticated,
            }
        elif message_type == "AuthenticationTokenRequest":
            if not self.approve:
                await self._error(
                    writer, request_id, 50,
                    "User has denied API access for your plugin.")
                return
            self.issued_tokens += 1
            data = {"authenticationToken": self.token}
        elif message_type == "AuthenticationRequest":
            received = (message.get("data") or {}).get(
                "authenticationToken")
            self.authenticated = received == self.token
            data = {
                "authenticated": self.authenticated,
                "reason": "Token valid." if self.authenticated
                          else "Invalid token.",
            }
        elif message_type == "ParameterCreationRequest":
            payload = message.get("data") or {}
            name = payload.get("parameterName")
            if self.reject_custom_params:
                await self._error(
                    writer, request_id, 1,
                    "Parameter creation limit reached for this plugin.")
                return
            self.custom_parameters.append(name)
            data = {
                "name": name,
                "addedBy": "Plugin",
                "value": payload.get("defaultValue"),
                "min": payload.get("min"),
                "max": payload.get("max"),
                "defaultValue": payload.get("defaultValue"),
            }
        elif message_type == "InputParameterListRequest":
            data = {
                "modelLoaded": True,
                "modelName": self.model_name,
                "modelID": "model-1",
                "defaultParameters": [
                    {"name": name, "addedBy": "VTube Studio",
                     "value": 0.0, "min": -1.0, "max": 1.0,
                     "defaultValue": 0.0}
                    for name in self.parameters
                ],
                "customParameters": [
                    {"name": name, "addedBy": "Plugin",
                     "value": 0.0, "min": -1.0, "max": 1.0,
                     "defaultValue": 0.0}
                    for name in self.custom_parameters
                ],
            }
        elif message_type == "InjectParameterDataRequest":
            payload = message.get("data") or {}
            values = payload.get("parameterValues") or []
            known = set(self.parameters) | set(self.custom_parameters)
            unknown = [value.get("id") for value in values
                       if value.get("id") not in known]
            if unknown:
                # InjectDataParamNameNotFound (ErrorID.cs в репозитории VTS)
                self.refusals += 1
                await self._error(
                    writer, request_id, 453,
                    f"Parameter not found: {unknown[0]}")
                return
            held = [value.get("id") for value in values
                    if value.get("id") in self.held_parameters]
            if held:
                # InjectDataParamControlledByOtherPlugin
                self.refusals += 1
                await self._error(
                    writer, request_id, 454,
                    "Parameter is being controlled by another plugin.")
                return
            self.injections.append(payload)
            data = {}
        else:
            await self._error(
                writer, request_id, 1, "Unknown message type")
            return
        await self._send(writer, {
            "apiName": "VTubeStudioPublicAPI",
            "apiVersion": "1.0",
            "timestamp": 0,
            "requestID": request_id,
            "messageType": str(message_type).replace(
                "Request", "Response"),
            "data": data,
        })

    async def _error(self, writer, request_id, error_id, message) -> None:
        await self._send(writer, {
            "apiName": "VTubeStudioPublicAPI",
            "apiVersion": "1.0",
            "timestamp": 0,
            "requestID": request_id,
            "messageType": "APIError",
            "data": {"errorID": error_id, "message": message},
        })

    async def _send(self, writer, message: dict) -> None:
        writer.write(_server_frame(
            0x1, json.dumps(message).encode("utf-8")))
        await writer.drain()


@contextlib.asynccontextmanager
async def fake_vts(**options):
    fake = FakeVTS(**options)
    server = await asyncio.start_server(fake.handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    fake.url = f"ws://127.0.0.1:{port}"
    try:
        yield fake
    finally:
        server.close()
        with contextlib.suppress(Exception):
            await server.wait_closed()


def _client(fake: FakeVTS, tmp_path, **kwargs) -> VtubeStudioClient:
    kwargs.setdefault("request_timeout", 2.0)
    kwargs.setdefault("approval_timeout", 2.0)
    return VtubeStudioClient(
        fake.url, token_path=tmp_path / "vts_token.json", **kwargs)


def _frame_values(payload: dict) -> dict[str, float]:
    return {item["id"]: item["value"]
            for item in payload.get("parameterValues") or []}


class _FakeVTSThread:
    """Фейковый VTS на отдельном loop-потоке: main() зовёт asyncio.run сам."""

    def __init__(self, **options) -> None:
        self.fake = FakeVTS(**options)
        self._ready = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._stop = asyncio.Event()
        try:
            loop.run_until_complete(self._serve())
        finally:
            loop.close()

    async def _serve(self) -> None:
        server = await asyncio.start_server(self.fake.handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        self.fake.url = f"ws://127.0.0.1:{port}"
        self._ready.set()
        await self._stop.wait()
        server.close()
        await server.wait_closed()
        await asyncio.sleep(0.05)

    def __enter__(self) -> FakeVTS:
        self._thread.start()
        assert self._ready.wait(5), "fake VTS did not start"
        return self.fake

    def __exit__(self, *exc_info) -> None:
        assert self._loop is not None and self._stop is not None
        self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(5)


# ─── Клиент: адрес, auth, токен, инъекция ───


def test_only_local_ws_urls_are_accepted():
    assert parse_local_url("ws://127.0.0.1:8001") == (
        "127.0.0.1", 8001, "/")
    assert parse_local_url("ws://localhost:9000/api") == (
        "localhost", 9000, "/api")
    with pytest.raises(ValueError, match="local only"):
        VtubeStudioClient("ws://example.com:8001")
    with pytest.raises(ValueError, match="ws://"):
        VtubeStudioClient("wss://127.0.0.1:8001")


def test_connection_refused_is_a_clear_error():
    async def scenario():
        client = VtubeStudioClient(
            "ws://127.0.0.1:1", request_timeout=0.5)
        with pytest.raises(VtubeStudioUnavailable) as exc:
            await client.connect()
        return str(exc.value)

    message = asyncio.run(scenario())
    assert "not reachable" in message
    assert "Allow Plugin API access" in message


def test_authentication_requests_one_token_and_saves_it(tmp_path):
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            await client.connect()
            auth = await client.authenticate()
            await client.close()
            return fake, auth

    fake, auth = asyncio.run(scenario())
    assert auth.token_created is True
    assert fake.issued_tokens == 1
    saved = json.loads(
        (tmp_path / "vts_token.json").read_text(encoding="utf-8"))
    assert saved["token"] == fake.token
    assert saved["plugin_name"] == "Neuro"


def test_second_run_reuses_the_saved_token(tmp_path):
    async def scenario():
        async with fake_vts() as fake:
            first = _client(fake, tmp_path)
            await first.connect()
            await first.authenticate()
            await first.close()
            fake.authenticated = False   # VTS перезапустили
            second = _client(fake, tmp_path)
            await second.connect()
            auth = await second.authenticate()
            await second.close()
            return fake, auth

    fake, auth = asyncio.run(scenario())
    assert fake.issued_tokens == 1
    assert auth.token_created is False


def test_denied_plugin_access_keeps_the_token_out_of_the_error(tmp_path):
    async def scenario():
        async with fake_vts(approve=False) as fake:
            client = _client(fake, tmp_path)
            await client.connect()
            with pytest.raises(VtubeStudioAuthDenied) as exc:
                await client.authenticate()
            await client.close()
            return fake, str(exc.value)

    fake, message = asyncio.run(scenario())
    assert "denied" in message.lower()
    assert fake.token not in message
    assert not (tmp_path / "vts_token.json").exists()


def test_parameter_injection_uses_set_mode_and_face_found(tmp_path):
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            await client.connect()
            await client.authenticate()
            await client.inject_parameters(
                {"MouthSmile": 0.9, "MouthOpen": 0.25})
            await client.close()
            return fake

    fake = asyncio.run(scenario())
    payload = fake.injections[-1]
    assert payload["mode"] == "set"
    assert payload["faceFound"] is True
    assert payload["parameterValues"] == [
        {"id": "MouthOpen", "value": 0.25},
        {"id": "MouthSmile", "value": 0.9},
    ]


def test_server_pings_during_idle_and_the_connection_survives(tmp_path):
    """Живой прогон 2026-11-28: между репликами Нейро молчит, а VTS
    пингует клиентов и рвёт «мёртвых». Сторож канала отвечает на пинги,
    поэтому следующая инъекция проходит, а не падает с disconnect."""
    async def scenario():
        async with fake_vts(ping_after=3) as fake:
            client = _client(fake, tmp_path)
            await client.connect()
            await client.authenticate()
            # Пауза «она думает»: пинг прилетел сразу после ответа auth.
            await asyncio.sleep(0.1)
            await client.inject_parameters({"MouthSmile": 1.0})
            await client.close()
            return fake

    fake = asyncio.run(scenario())
    assert len(fake.injections) == 1


def test_client_does_not_ping_vts(tmp_path):
    """VTS не отвечает pong'ами (живой прогон 2026-11-28: обрывы 1002 на
    пинг-циклах библиотеки) — клиент вообще не шлёт пинги, живость
    канала держат инъекции моста."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            await client.connect()
            await client.authenticate()
            await asyncio.sleep(0.2)
            await client.close()
            return fake

    fake = asyncio.run(scenario())
    assert fake.client_pings == 0


def test_slow_injection_is_a_timeout_not_a_drop(tmp_path):
    """Живой прогон 2026-11-28: пока модель Нейро ест видеокарту, VTS
    отвечает с просадками. Таймаут — отдельная история: канал живой,
    следующий запрос проходит."""
    async def scenario():
        async with fake_vts(stall_injections=1, stall_injection_s=0.3) as fake:
            client = _client(fake, tmp_path, injection_timeout=0.2)
            await client.connect()
            await client.authenticate()

            with pytest.raises(VtubeStudioTimeout):
                await client.inject_parameters({"MouthSmile": 1.0})

            await client.inject_parameters({"MouthSmile": 0.5})
            await client.close()
            return fake

    fake = asyncio.run(scenario())
    assert len(fake.injections) == 2
    assert fake.injections[0]["parameterValues"][0]["value"] == 1.0


def test_unknown_parameter_is_an_api_error(tmp_path):
    async def scenario():
        async with fake_vts(parameters=["MouthSmile"]) as fake:
            client = _client(fake, tmp_path)
            await client.connect()
            await client.authenticate()
            with pytest.raises(VtubeStudioApiError) as exc:
                await client.inject_parameters(
                    {"MouthSmile": 1.0, "Nope": 1.0})
            await client.close()
            return exc.value

    error = asyncio.run(scenario())
    # InjectDataParamNameNotFound по ErrorID.cs репозитория VTS.
    assert error.error_id == 453


def test_silent_server_times_out_as_unavailable(tmp_path):
    async def scenario():
        async with fake_vts(silent=True) as fake:
            client = _client(fake, tmp_path, request_timeout=0.3)
            await client.connect()
            with pytest.raises(VtubeStudioUnavailable) as exc:
                await client.authenticate()
            await client.close()
            return str(exc.value)

    assert "did not answer" in asyncio.run(scenario())


# ─── Реакции §24 ───


@pytest.mark.parametrize("event_type, kwargs, expected", [
    ("ScenarioCompleted", {}, AvatarMood.JOY),
    ("PlanStepFailed", {"frustration": 0.1}, AvatarMood.SURPRISE),
    ("PlanStepFailed", {"frustration": 0.8}, AvatarMood.ANNOYANCE),
    ("ScenarioFailed", {"frustration": 0.7}, AvatarMood.ANNOYANCE),
    ("ActionFailed", {}, AvatarMood.SURPRISE),
    ("ActionBlocked", {}, AvatarMood.ANNOYANCE),
    ("MemoryRecalled", {}, AvatarMood.INTEREST),
    ("PublicThought", {}, AvatarMood.INTEREST),
    ("ScenarioStarted", {}, AvatarMood.INTEREST),
    ("EmotionChanged", {"curiosity": 0.9}, AvatarMood.INTEREST),
    ("EmotionChanged", {"curiosity": 0.3}, None),
    ("SnapshotSaved", {}, None),
])
def test_events_map_to_the_four_roadmap_reactions(
        event_type, kwargs, expected):
    assert mood_for_event(event_type, **kwargs) is expected


def test_parameter_frame_uses_only_parameters_the_model_has():
    available = frozenset({"MouthSmile", "BrowLeftY"})
    joy = parameter_frame(AvatarMood.JOY, available)

    assert set(joy) == available
    assert joy["MouthSmile"] == 1.0
    assert parameter_frame(AvatarMood.CALM, frozenset()) == {}


def test_anger_lowers_the_brows_the_model_actually_hears():
    """Файл модели hiyori_vts (2026-11-30): брови слушают один вход Brows
    0..1 — 0 опущены и сведены, 1 подняты; BrowLeftY/BrowRightY и FaceAngry
    в ней не привязаны. Догадка от 28.11 «брови вниз не идут» была вот
    этим: мост говорил с бровями входом, которого модель не слышит, и
    злость выходила одной грустью."""
    anger = parameter_frame(
        AvatarMood.ANNOYANCE,
        frozenset({"FaceAngry", "MouthSmile", "BrowLeftY", "Brows",
                   "EyeOpenLeft"}))

    assert anger["Brows"] == 0.0            # опущены и сведены
    assert anger["FaceAngry"] == 1.0        # для моделей, где он привязан
    assert anger["MouthSmile"] == 0.0
    assert anger["EyeOpenLeft"] == 0.3      # прищур — иначе читается обидой
    assert parameter_frame(AvatarMood.SURPRISE, frozenset({"Brows"})) == {
        "Brows": 1.0}
    assert parameter_frame(AvatarMood.CALM, frozenset({"Brows"})) == {
        "Brows": 0.5}


def test_direct_command_holds_longer_than_automatic_reactions():
    controller = MoodController(hold_s=2.0, cooldown_s=0.5)

    controller.note("ScenarioCompleted", now=100.0)
    controller.force(AvatarMood.JOY, now=100.5, hold_s=4.5)

    assert controller.current(102.0) is AvatarMood.JOY
    assert controller.current(104.6) is AvatarMood.JOY
    assert controller.current(105.2) is AvatarMood.CALM


def test_mood_controller_holds_then_returns_to_calm():
    controller = MoodController(hold_s=2.0, cooldown_s=0.5)

    assert controller.note("ScenarioCompleted", now=100.0) is AvatarMood.JOY
    assert controller.current(101.0) is AvatarMood.JOY
    assert controller.current(102.5) is AvatarMood.CALM


def test_mood_controller_blocks_flapping_but_lets_frustration_win():
    controller = MoodController(hold_s=2.0, cooldown_s=0.5)
    controller.note("ScenarioCompleted", now=100.0)

    # Более слабая реакция не перебивает удерживаемую радость.
    assert controller.note("PublicThought", now=100.5) is None
    # Раздражение важнее — пробивается сразу.
    assert controller.note(
        "ActionBlocked", now=100.6) is AvatarMood.ANNOYANCE
    # Повтор того же настроения продлевает удержание, но не эмитится.
    assert controller.note("ActionBlocked", now=102.0) is None
    assert controller.current(103.0) is AvatarMood.ANNOYANCE


def test_blend_frame_moves_smoothly_to_the_target():
    calm = parameter_frame(AvatarMood.CALM, frozenset({"MouthSmile"}))
    joy = parameter_frame(AvatarMood.JOY, frozenset({"MouthSmile"}))

    halfway = blend_frame(calm, joy, 0.5)
    assert calm["MouthSmile"] < halfway["MouthSmile"] < joy["MouthSmile"]
    assert blend_frame(calm, joy, 1.0) == joy


# ─── Маркеры эмоций: её воля над лицом (--chat) ───


@pytest.mark.parametrize("text, clean, mood", [
    ("Вот так лучше? [радость]", "Вот так лучше?", AvatarMood.JOY),
    ("[удивление]", "", AvatarMood.SURPRISE),
    ("Так-то лучше. [НЕДОВОЛЬСТВО]", "Так-то лучше.",
     AvatarMood.ANNOYANCE),
    ("Ой, что это там? [интерес]", "Ой, что это там?", AvatarMood.INTEREST),
    # Живой прогон 2026-11-28: маркер в середине многострочной реплики.
    ("Вот такая улыбка: [радость]\nНадеюсь, теперь видно.",
     "Вот такая улыбка:\nНадеюсь, теперь видно.", AvatarMood.JOY),
    ("Сначала [радость], потом [удивление]", "Сначала, потом",
     AvatarMood.SURPRISE),
    # Живой прогон 2026-11-30: на «закрой рот» она написала «[нормально]»
    # — слово выбрала сама, когда маркера покоя у неё не было.
    ("Вот так. [нормально]", "Вот так.", AvatarMood.CALM),
    ("Так спокойнее [Спокойно]", "Так спокойнее", AvatarMood.CALM),
    ("Сначала [радость], потом [спокойно]", "Сначала, потом",
     AvatarMood.CALM),
    ("Просто слова без маркера", "Просто слова без маркера", None),
    # Чужой маркер — тоже скобки: из показа вырезается, командой не становится.
    ("Улыбнусь-ка я не тем маркером [вот так]",
     "Улыбнусь-ка я не тем маркером", None),
    ("Хорошо [довольно]", "Хорошо", None),
    # Сноски и цифры — не маркеры, остаются как написаны.
    ("Как в [1] написано", "Как в [1] написано", None),
    ("Всё как в [см. выше] тексте", "Всё как в [см. выше] тексте", None),
])
def test_reply_markers_are_commands_to_the_face(text, clean, mood):
    shown, command = extract_mood_command(text)

    assert shown == clean
    assert command is mood


def test_direct_command_beats_priority_and_cooldown():
    controller = MoodController(hold_s=2.0, cooldown_s=0.5)
    controller.note("ScenarioCompleted", now=100.0)

    # Маркер от неё — прямая воля: перебивает удерживаемую радость
    # мгновенно, без кулдауна.
    assert controller.force(
        AvatarMood.ANNOYANCE, now=100.1) is AvatarMood.ANNOYANCE
    assert controller.current(100.2) is AvatarMood.ANNOYANCE
    assert controller.current(103.2) is AvatarMood.CALM


def test_known_markers_of_hands_survive_the_cut_of_foreign_ones():
    """Жесты рук — тоже слова в скобках. Вырезка чужих маркеров лица
    обязана их оставлять: их разбирает cut_gesture_marker следующим
    шагом (поймано 2026-11-30: без known «[помахать]» терялся)."""
    shown, command = extract_mood_command(
        "Смотри [помахать] и [довольно], потом [поднять_руки]",
        known=GESTURES)

    assert command is None
    assert shown == "Смотри [помахать] и, потом [поднять_руки]"


def test_her_calm_marker_closes_the_face_at_once():
    """«Закрой рот»: маркер покоя гасит улыбку сразу, а не по истечении
    удержания, и держится, пока она не велит иное или не случится событие."""
    controller = MoodController()
    controller.force(AvatarMood.JOY, now=100.0, hold_s=4.5)

    assert controller.force(AvatarMood.CALM, now=101.0, hold_s=4.5) \
        is AvatarMood.CALM
    assert controller.current(101.1) is AvatarMood.CALM
    assert controller.current(130.0) is AvatarMood.CALM
    # Событие по-прежнему возвращает лицо в игру.
    assert controller.note("ScenarioCompleted", now=130.1) \
        is AvatarMood.JOY


# ─── Мост: шина событий → VTS, изоляция сбоев ───


def test_bridge_shows_joy_then_releases_control(tmp_path):
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit,
                tick_s=0.02, transition_s=0.05)
            await bridge.start()
            await bus.publish(new_event("ScenarioCompleted"))
            await asyncio.sleep(0.3)
            await bridge.stop()
            bus.stop()
            await task
            return fake, emitted

    fake, emitted = asyncio.run(scenario())
    types = [event.type for event in emitted]
    assert "AvatarConnected" in types
    assert any(event.type == "AvatarMoodChanged"
               and event.payload.get("mood") == "joy"
               for event in emitted)
    smiles = [_frame_values(payload).get("MouthSmile")
              for payload in fake.injections]
    assert max(value for value in smiles if value is not None) > 0.5
    # На выходе мост отдаёт спокойное лицо и отпускает параметры.
    assert _frame_values(fake.injections[-1])["MouthSmile"] == 0.15


def test_her_marker_moves_the_face_directly(tmp_path):
    """Маркер из реплики Нейро — прямая команда лицу: настроение
    ставится сразу, поверх автоматических реакций, с пометкой
    trigger=command в журнале."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit,
                tick_s=0.02, transition_s=0.05)
            await bridge.start()
            await bus.publish(new_event(
                "AvatarMoodCommand", payload={"mood": "joy"}))
            await asyncio.sleep(0.3)
            await bridge.stop()
            bus.stop()
            await task
            return fake, emitted

    fake, emitted = asyncio.run(scenario())
    assert any(event.type == "AvatarMoodChanged"
               and event.payload.get("mood") == "joy"
               and event.payload.get("trigger") == "command"
               for event in emitted)
    smiles = [_frame_values(payload).get("MouthSmile")
              for payload in fake.injections]
    assert max(value for value in smiles if value is not None) > 0.5


def test_her_calm_marker_closes_the_smile_on_the_bridge(tmp_path):
    """Живой прогон 2026-11-30: «закрой рот» — лицо возвращается в норму
    сразу по её маркеру, а не когда истечёт удержание улыбки."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit,
                tick_s=0.02, transition_s=0.05)
            await bridge.start()
            await bus.publish(new_event(
                "AvatarMoodCommand", payload={"mood": "joy"}))
            await asyncio.sleep(0.2)              # улыбка держалась бы 4.5 с
            smiles = [_frame_values(payload).get("MouthSmile")
                      for payload in fake.injections]
            await bus.publish(new_event(
                "AvatarMoodCommand", payload={"mood": "calm"}))
            await asyncio.sleep(0.6)              # улыбка держалась бы 4.5 с
            closed = [_frame_values(payload).get("MouthSmile")
                      for payload in fake.injections[len(smiles):]]
            moods = [(event.payload.get("mood"), event.payload.get("trigger"))
                     for event in emitted
                     if event.type == "AvatarMoodChanged"]
            await bridge.stop()
            bus.stop()
            await task
            return smiles, closed, moods

    smiles, closed, moods = asyncio.run(scenario())
    assert max(value for value in smiles if value is not None) > 0.5
    # Мост перестаёт слать, когда лицо в норме с точностью до сотой:
    # улыбка в полсекунды после «закрой» почти сошла — а держалась бы 4.5 с.
    assert closed[-1] == min(closed) and closed[-1] < 0.17
    assert ("calm", "command") in moods


def test_a_command_with_an_unknown_mood_changes_nothing(tmp_path):
    """Модель написала не маркер, а что-то своё: мост не падает и лицо
    не дёргает — чат продолжается как без команды."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit,
                tick_s=0.02, transition_s=0.05)
            await bridge.start()
            before = len(fake.injections)
            await bus.publish(new_event(
                "AvatarMoodCommand", payload={"mood": "вот так"}))
            await asyncio.sleep(0.1)
            # Мост в покое всё равно шлёт микродвижения — лицо при этом
            # остаётся спокойным.
            after = [_frame_values(payload)["MouthSmile"]
                     for payload in fake.injections[before:]]
            assert after and set(after) == {0.15}
            await bridge.stop()
            bus.stop()
            await task
            return emitted

    emitted = asyncio.run(scenario())
    assert not [event for event in emitted
                if event.type == "AvatarMoodChanged"
                and event.payload.get("trigger") == "command"]


def test_slow_vts_warns_once_and_keeps_going(tmp_path, capsys):
    """VTS тупит (модель Нейро ест видеокарту), но жив: один таймаут —
    предупреждение и продолжение, лицо двигается дальше, канал рвётся
    только после нескольких подряд."""
    async def scenario():
        async with fake_vts(stall_injections=2, stall_injection_s=0.12) as fake:
            client = _client(fake, tmp_path, injection_timeout=0.1)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit,
                tick_s=0.02, transition_s=0.05)
            await bridge.start()
            await bus.publish(new_event(
                "AvatarMoodCommand", payload={"mood": "joy"}))
            await asyncio.sleep(0.4)
            still_running = bridge.running
            await bridge.stop()
            bus.stop()
            await task
            return still_running

    assert asyncio.run(scenario()) is True
    warnings = capsys.readouterr().out.count("AvatarWarning")
    assert warnings == 1


def test_vts_that_never_answers_disconnects_the_avatar(tmp_path):
    """VTS не отвечает совсем: после трёх таймаутов подряд мост честно
    отсоединяется, задача продолжается без лица."""
    async def scenario():
        async with fake_vts(stall_injections=10**6, stall_injection_s=0.08) as fake:
            client = _client(fake, tmp_path, injection_timeout=0.05)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit,
                tick_s=0.02, transition_s=0.05)
            await bridge.start()
            await bus.publish(new_event(
                "AvatarMoodCommand", payload={"mood": "joy"}))
            await asyncio.sleep(0.5)
            still_running = bridge.running
            await bridge.stop()
            bus.stop()
            await task
            return still_running, emitted

    still_running, emitted = asyncio.run(scenario())
    assert still_running is False
    assert any(event.type == "AvatarDisconnected" for event in emitted)


def test_a_dead_avatar_never_breaks_the_task(tmp_path):
    async def scenario():
        async with fake_vts(close_after_parameters=True) as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit,
                tick_s=0.02, transition_s=0.05, reconnect_delays=())
            await bridge.start()
            # Аватар нужен только на реакции: спокойный мост не шлёт
            # параметры, поэтому смерть канала ловится на первом же
            # событии.
            await bus.publish(new_event("ScenarioCompleted"))
            await asyncio.sleep(0.3)
            await bridge.stop()   # не должен бросить
            bus.stop()
            await task
            return bridge, emitted

    bridge, emitted = asyncio.run(scenario())
    assert bridge.running is False
    assert any(event.type == "AvatarDisconnected"
               and event.payload.get("reason") == "connection lost"
               for event in emitted)


def test_idle_connection_refreshes_itself(tmp_path):
    """Спокойная Нейро молчит, а VTS рвёт молчащие соединения (живой
    прогон 2026-11-28): раз в idle_refresh_s мост шлёт спокойный кадр —
    соединение не простаивает, лицо не меняется."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit,
                tick_s=0.02, transition_s=0.05, idle_refresh_s=0.1)
            await bridge.start()
            await asyncio.sleep(0.4)
            await bridge.stop()
            bus.stop()
            await task
            return fake, emitted

    fake, emitted = asyncio.run(scenario())
    assert len(fake.injections) >= 2
    assert all(_frame_values(payload)["MouthSmile"] == 0.15
               for payload in fake.injections)
    assert not [event for event in emitted
                if event.type == "AvatarMoodChanged"]


def test_idle_life_stays_inside_the_model_ranges_and_is_reproducible():
    """Микродвижения покоя не выходят за входы VTS (углы головы и взгляд
    hiyori_vts), а с одним зерном движение воспроизводится — в тестах и
    при повторе."""

    def minute(seed):
        life = IdleLife(seed=seed)
        return [life.frame(t) for t in (index * 0.25 for index in range(241))]

    first = minute(11)

    assert first == minute(11)
    assert first != minute(12)
    for frame in first:
        assert abs(frame["FaceAngleX"]) <= 30
        assert abs(frame["FaceAngleY"]) <= 20
        assert abs(frame["FaceAngleZ"]) <= 30
        assert abs(frame["EyeRightX"]) <= 0.35
        assert abs(frame["EyeRightY"]) <= 0.2
        for lid in ("EyeOpenLeft", "EyeOpenRight"):
            if lid in frame:
                assert 0.0 <= frame[lid] <= 1.0


def test_idle_life_blinks_and_now_and_then_moves_the_head():
    """В покое она моргает и время от времени наклоняет голову — а первые
    секунды после старта только маленькая поза, без рывка."""

    def biggest(span):
        return max(abs(frame[axis]) for frame in span for axis in HEAD_AXES)

    life = IdleLife(seed=3)
    frames = [life.frame(t) for t in (index * 0.05 for index in range(801))]

    lids = [frame["EyeOpenLeft"] for frame in frames
            if "EyeOpenLeft" in frame]
    assert lids and min(lids) == 0.0                    # закрыла до конца
    assert max(lids[lids.index(min(lids)):]) > 0.9       # и открыла глаза
    assert biggest(frames[:200]) < 12                    # 10 с — малая поза
    assert biggest(frames) >= 12                         # потом наклон


def test_the_bridge_keeps_her_alive_while_she_is_idle(tmp_path):
    """Живая, когда молчит: мост не ждёт 15 секунд — каждый тик едет
    спокойное лицо с микродвижениями головы и взгляда, и она моргает."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit, tick_s=0.02, transition_s=0.05,
                idle=IdleLife(seed=1))
            await bridge.start()
            await asyncio.sleep(1.6)
            frames = [_frame_values(payload) for payload in fake.injections]
            await bridge.stop()
            bus.stop()
            await task
            return frames, emitted

    frames, emitted = asyncio.run(scenario())
    assert len(frames) >= 8                       # не молчит по 15 секунд
    assert all(frame["MouthSmile"] == 0.15 for frame in frames)   # лицо спокойно
    assert any(frame.get("FaceAngleZ") for frame in frames)       # голова живёт
    assert min(frame.get("EyeOpenLeft", 1.0) for frame in frames) == 0.0   # до конца
    assert not [event for event in emitted
                if event.type == "AvatarMoodChanged"]


def test_a_blink_during_an_emotion_keeps_the_squint(tmp_path):
    """Моргание во время эмоции закрывает глаза от её ширины: у радости
    прищур 0.35 — веки не распахиваются шире прищура на краях огибающей."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            bridge = AvatarBridge(
                client, bus=bus, emit=lambda event: None, tick_s=0.02,
                transition_s=0.05, idle=IdleLife(seed=1))
            await bridge.start()
            await bus.publish(new_event(
                "AvatarMoodCommand", payload={"mood": "joy"}))
            await asyncio.sleep(1.6)
            lids = [_frame_values(payload)["EyeOpenLeft"]
                    for payload in fake.injections]
            await bridge.stop()
            bus.stop()
            await task
            return lids

    lids = asyncio.run(scenario())
    assert lids and max(lids) <= 0.36     # не шире прищура
    assert min(lids) == 0.0               # и закрыла до конца


def test_the_bridge_runs_at_sixty_frames_a_second(tmp_path):
    """Живой прогон 2026-12-01: анимации шли ступеньками — мост слал
    четыре кадра в секунду, а «на двадцати» системный таймер Windows
    превращал паузы 50 мс в 63 мс: 16 неравномерных кадров. Теперь
    шестьдесят по расписанию и с точным таймером. Снижение до 4 (а до
    того до 10) Гц объясняли «заливанием сервера» — на деле канал рвался
    из-за пропущенного пинга во время ввода."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            # Момент каждого кадра точными часами: ровность темпа.
            stamps: list[float] = []
            original = client.inject_parameters

            async def timed(values, **kwargs):
                stamps.append(time.perf_counter())
                return await original(values, **kwargs)

            client.inject_parameters = timed
            bridge = AvatarBridge(client, bus=bus, emit=lambda event: None)
            await bridge.start()                 # темп по умолчанию
            await asyncio.sleep(0.6)
            sent = len(fake.injections)
            await bridge.stop()
            bus.stop()
            await task
            gaps = [b - a for a, b in zip(stamps, stamps[1:])]
            return sent, bridge._tick_s, gaps

    sent, tick, gaps = asyncio.run(scenario())
    assert tick == 1 / 60
    assert sent >= 30                              # не четыре и не шестнадцать
    assert statistics.median(gaps) <= 0.020        # и интервалы ровные


def test_her_closed_eyes_stay_shut_until_she_opens_them(tmp_path):
    """«Закрой глаза и не открывай, пока я не скажу» (живой прогон
    2026-12-01): Нейро ответила словами, глазами ничего не произошло.
    Маркер [закрыть глаза] держит веки закрытыми до конца — до её
    маркера [открыть глаза]."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            bridge = AvatarBridge(
                client, bus=bus, emit=lambda event: None, tick_s=0.02,
                transition_s=0.05)
            await bridge.start()
            await bus.publish(new_event(
                "AvatarLidsCommand", payload={"closed": True}))
            await asyncio.sleep(0.3)
            shut = [_frame_values(payload) for payload in fake.injections]
            await bus.publish(new_event(
                "AvatarLidsCommand", payload={"closed": False}))
            # Дольше моргания покоя: в покое мост шлёт веки только моргая,
            # и после открытия они должны снова открываться до конца.
            await asyncio.sleep(1.3)
            opened = [_frame_values(payload)
                      for payload in fake.injections[len(shut):]]
            await bridge.stop()
            bus.stop()
            await task
            return shut, opened

    shut, opened = asyncio.run(scenario())
    assert shut and all(
        frame.get("EyeOpenLeft") == 0.0 and frame.get("EyeOpenRight") == 0.0
        for frame in shut)                         # каждый кадр — закрыты
    # и снова открыты: не сплошные нули, и есть открытые до конца
    assert opened and any(frame.get("EyeOpenLeft", 1.0) >= 0.9
                          for frame in opened)


def test_an_emotion_opens_the_eyes_she_closed(tmp_path):
    """Эмоция показывает глаза: закрытые по маркеру веки открываются,
    иначе улыбка осталась бы незримой."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            bridge = AvatarBridge(
                client, bus=bus, emit=lambda event: None, tick_s=0.02,
                transition_s=0.05, idle=IdleLife(seed=1))
            await bridge.start()
            await asyncio.sleep(0.6)              # первое моргание позади
            await bus.publish(new_event(
                "AvatarLidsCommand", payload={"closed": True}))
            await asyncio.sleep(0.2)
            before = len(fake.injections)
            await bus.publish(new_event(
                "AvatarMoodCommand", payload={"mood": "joy"}))
            await asyncio.sleep(0.3)
            joy = [_frame_values(payload)
                   for payload in fake.injections[before:]]
            await bridge.stop()
            bus.stop()
            await task
            return joy

    joy = asyncio.run(scenario())
    assert joy and max(frame["EyeOpenLeft"] for frame in joy) == 0.35


def test_closed_eyes_do_not_stay_shut_forever(tmp_path):
    """Страховка: если она забыла маркер [открыть глаза], веки
    открываются сами через lids_hold_s."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            bridge = AvatarBridge(
                client, bus=bus, emit=lambda event: None, tick_s=0.02,
                transition_s=0.05, idle=IdleLife(seed=1), lids_hold_s=0.3)
            await bridge.start()
            await bus.publish(new_event(
                "AvatarLidsCommand", payload={"closed": True}))
            await asyncio.sleep(0.9)
            lids = [_frame_values(payload).get("EyeOpenLeft")
                    for payload in fake.injections]
            await bridge.stop()
            bus.stop()
            await task
            return lids

    lids = asyncio.run(scenario())
    assert 0.0 in lids                            # были закрыты
    assert lids[-1] != 0.0                       # и открылись сами


def test_lids_markers_are_commands_to_her_eyes():
    shown, closed = cut_lids_marker("Хорошо, закрываю. [закрыть глаза]")

    assert shown == "Хорошо, закрываю."
    assert closed is True
    assert cut_lids_marker("Открыла. [ОТКРЫТЬ ГЛАЗА]") == ("Открыла.", False)
    assert cut_lids_marker("Просто слова") == ("Просто слова", None)
    # В вырезке чужих маркеров лица эти остаются на месте: их разбирает
    # следующий шаг.
    shown, command = extract_mood_command(
        "Смотри [закрыть глаза] и [довольно]", known=LIDS_MARKERS)
    assert shown == "Смотри [закрыть глаза] и"
    assert LIDS == ("EyeOpenLeft", "EyeOpenRight")


def test_idle_life_can_be_switched_off(tmp_path):
    """idle_life=False — прежний мост: в покое молчит и раз в
    idle_refresh_s напоминает о себе спокойным кадром."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            bridge = AvatarBridge(
                client, bus=bus, emit=lambda event: None, tick_s=0.02,
                transition_s=0.05, idle_life=False, idle_refresh_s=5.0)
            await bridge.start()
            await asyncio.sleep(0.4)
            sent = len(fake.injections)
            await bridge.stop()
            bus.stop()
            await task
            return sent

    assert asyncio.run(scenario()) == 0


def test_chat_thoughts_do_not_drown_her_own_markers(tmp_path):
    """Живой прогон 2026-11-28: авто-интерес на каждую мысль топил её
    маркеры (18 авто-интересов против 10 её команд за разговор). В
    переписке лицо слушается только её воли; в задачах PublicThought
    по-прежнему значит интерес."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit,
                tick_s=0.02, transition_s=0.05)
            await bridge.start()
            await bus.publish(new_event(
                "PublicThought",
                payload={"scenario": "chat", "thought": "думаю над репликой"}))
            await asyncio.sleep(0.15)
            await bus.publish(new_event(
                "PublicThought", payload={"thought": "мысль из задачи"}))
            await asyncio.sleep(0.3)
            await bridge.stop()
            bus.stop()
            await task
            return emitted

    emitted = asyncio.run(scenario())
    moods = [(event.payload.get("mood"), event.payload.get("trigger"))
             for event in emitted
             if event.type == "AvatarMoodChanged"]
    assert moods == [("interest", "PublicThought")]


def test_avatar_events_are_registered_optional():
    for event_type in ("AvatarConnected", "AvatarDisconnected",
                       "AvatarMoodChanged", "AvatarMoodCommand",
                       "AvatarGestureCommand", "AvatarLidsCommand"):
        assert registered_criticality(event_type) is Criticality.OPTIONAL


def test_bridge_reconnects_after_vts_closes_the_channel(tmp_path):
    """Живой прогон 2026-11-28: VTS рвёт канал посреди переписки. Мост
    молча чинит сам — переподключается с сохранённым токеном (без
    попапа) и продолжает двигать лицо."""
    async def scenario():
        async with fake_vts(close_after_injections=3) as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit,
                tick_s=0.02, transition_s=0.05,
                reconnect_delays=(0.05, 0.05, 0.05))
            await bridge.start()
            await bus.publish(new_event(
                "AvatarMoodCommand", payload={"mood": "joy"}))
            await asyncio.sleep(0.3)
            injections_before = len(fake.injections)
            await bus.publish(new_event(
                "AvatarMoodCommand", payload={"mood": "surprise"}))
            await asyncio.sleep(0.3)
            still_running = bridge.running
            injections_after = len(fake.injections)
            await bridge.stop()
            bus.stop()
            await task
            return (still_running, emitted, injections_before,
                    injections_after)

    still_running, emitted, before, after = asyncio.run(scenario())
    assert still_running is True
    assert any(event.type == "AvatarDisconnected"
               and event.payload.get("reason") == "connection lost"
               for event in emitted)
    reconnected = [event for event in emitted
                   if event.type == "AvatarConnected"
                   and event.payload.get("reason") == "reconnected"]
    assert len(reconnected) >= 1
    heard = set(reconnected[0].payload.get("parameters") or [])
    # Лицо, брови, глаза, углы головы и взгляд — как у hiyori_vts.
    assert {"MouthSmile", "Brows", "FaceAngleZ", "EyeRightX"} <= heard
    # Инъекции шли и до, и после обрыва.
    assert before >= 3
    assert after > before


def test_a_channel_lost_in_silence_is_noticed_at_once(tmp_path):
    """Живой прогон 2026-11-28: VTS рвёт канал кодом 1002, когда Нейро
    спокойна и мост молчит. Раньше мост узнавал о разрыве только от
    следующего кадра — через idle_refresh_s (до 15 с) — и столько же
    не возвращал лицо. Теперь читатель сообщает о разрыве сразу."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted, lost_at = [], []

            async def emit(event):
                emitted.append(event)
                if event.type == "AvatarDisconnected":
                    lost_at.append(time.monotonic())

            bridge = AvatarBridge(
                client, bus=bus, emit=emit, tick_s=0.02, transition_s=0.05,
                reconnect_delays=(), idle_refresh_s=5.0)
            await bridge.start()
            await asyncio.sleep(0.1)      # мост в покое: молчит до 5 с
            died = time.monotonic()
            await fake.drop_channel()
            await asyncio.sleep(0.3)
            running = bridge.running
            await bridge.stop()
            bus.stop()
            await task
            return running, lost_at, emitted, died

    running, lost_at, emitted, died = asyncio.run(scenario())
    assert running is False
    # До фикса мост ждал бы следующий кадр — все 5 секунд.
    assert len(lost_at) == 1
    assert lost_at[0] - died < 2.0
    lost = [event for event in emitted
            if event.type == "AvatarDisconnected"]
    assert lost[0].payload.get("reason") == "connection lost"
    assert "code 1002" in lost[0].payload.get("error", "")
    assert "peer first" in lost[0].payload.get("error", "")


def test_each_reconnect_attempt_opens_a_new_socket(tmp_path):
    """Живой прогон 2026-11-29 20:07: VTS принимает подключение и
    молчит. Мост «пробовал три раза», но все попытки уходили в один и
    тот же зависший сокет — VTS видел одно подключение вместо трёх.
    Теперь неудачная попытка закрывает сокет, и каждая следующая —
    новое подключение: два молчания, на третьем VTS ожил."""
    async def scenario():
        async with fake_vts(mute_connections={2, 3}) as fake:
            client = _client(fake, tmp_path, request_timeout=0.2)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit, tick_s=0.02, transition_s=0.05,
                reconnect_delays=(0.05, 0.05, 0.05), retry_s=5.0,
                idle_refresh_s=5.0)
            await bridge.start()
            await fake.drop_channel()
            await asyncio.sleep(1.5)
            running = bridge.running
            await bridge.stop()
            bus.stop()
            await task
            return running, fake, emitted

    running, fake, emitted = asyncio.run(scenario())
    # Старт + два молчаливых + живое: каждая попытка — свой сокет.
    assert fake.tcp_connections == 4
    assert running is True
    assert any(event.type == "AvatarConnected"
               and event.payload.get("reason") == "reconnected"
               for event in emitted)
    # Сохранённый токен сработал, нового попапа не было.
    assert fake.issued_tokens == 1


def test_the_bridge_keeps_trying_after_the_fast_attempts(tmp_path, capsys):
    """Живой прогон 2026-11-29 20:07: после трёх быстрых попыток мост
    сдавался — и до конца переписки лицо не работало. VTS может
    отсутствовать дольше (его перезапустили), поэтому мост продолжает
    раз в retry_s, пока работает сам, и возвращается без помощи."""
    async def scenario():
        fake = FakeVTS()
        server = await asyncio.start_server(fake.handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        client = VtubeStudioClient(
            f"ws://127.0.0.1:{port}",
            token_path=tmp_path / "vts_token.json",
            request_timeout=0.2, approval_timeout=2.0)
        bus = EventBus()
        task = asyncio.create_task(bus.run())
        await asyncio.sleep(0)
        emitted = []

        async def emit(event):
            emitted.append(event)

        bridge = AvatarBridge(
            client, bus=bus, emit=emit, tick_s=0.02, transition_s=0.05,
            reconnect_delays=(0.05, 0.05), retry_s=0.2, idle_refresh_s=5.0)

        async def refuse(reader, writer):
            writer.close()       # VTS нет: соединение закрывают сразу

        try:
            await bridge.start()
            await fake.drop_channel()
            # VTS закрыли: обе быстрые попытки уходят в отказ. (Просто
            # закрытый порт не годится: на машинах с фильтром loopback
            # отказ приходит только через две секунды.)
            server.close()
            with contextlib.suppress(Exception):
                await server.wait_closed()
            closed = await asyncio.start_server(refuse, "127.0.0.1", port)
            await asyncio.sleep(0.4)
            # VTS запустили снова — на том же порту.
            closed.close()
            with contextlib.suppress(Exception):
                await closed.wait_closed()
            server = await asyncio.start_server(
                fake.handler, "127.0.0.1", port)
            await asyncio.sleep(1.2)
            running = bridge.running
            await bridge.stop()
        finally:
            server.close()
            bus.stop()
            await task
        return running, emitted

    running, emitted = asyncio.run(scenario())
    assert running is True
    assert any(event.type == "AvatarConnected"
               and event.payload.get("reason") == "reconnected"
               for event in emitted)
    assert "trying again every" in capsys.readouterr().out


def test_a_slow_handshake_is_a_live_vts(tmp_path):
    """Занятый VTS может отвечать на подключение дольше, чем на запрос.
    Раньше на handshake давались те же три секунды, что на запрос (в
    тесте — 0.2), и живой VTS получал отказ. Теперь у подключения свой,
    щедрый таймаут."""
    class SlowHandshakeVTS(FakeVTS):
        async def handler(self, reader, writer):
            await asyncio.sleep(0.6)       # main thread занят
            await super().handler(reader, writer)

    async def scenario():
        fake = SlowHandshakeVTS()
        server = await asyncio.start_server(fake.handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        url = f"ws://127.0.0.1:{port}"
        patient = VtubeStudioClient(
            url, token_path=tmp_path / "vts_token.json",
            request_timeout=0.2, approval_timeout=2.0)
        await patient.connect()
        await patient.authenticate()
        await patient.close()
        impatient = VtubeStudioClient(
            url, token_path=tmp_path / "vts_token.json",
            request_timeout=0.2, approval_timeout=2.0,
            connect_timeout=0.2)
        refused = ""
        try:
            await impatient.connect()
        except VtubeStudioUnavailable as exc:
            refused = str(exc)
        with contextlib.suppress(Exception):
            await impatient.close()
        server.close()
        return fake, refused

    fake, refused = asyncio.run(scenario())
    assert fake.issued_tokens == 1          # терпеливый дождался
    assert "timed out" in refused           # нетерпеливый — честный отказ


def test_denied_access_stops_the_reconnect(tmp_path, capsys):
    """Создатель отозвал доступ плагину, пока канал рвался: VTS отвечает
    «доступ отклонён». Это не временная беда — повторять бессмысленно
    и назойливо (каждая попытка — новый попап). Мост прекращает
    попытки и называет причину."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit, tick_s=0.02, transition_s=0.05,
                reconnect_delays=(0.05, 0.05), retry_s=0.2,
                idle_refresh_s=5.0)
            await bridge.start()            # токен получен и сохранён
            # Доступ отозван: старый токен недействителен, новый не дадут.
            fake.token = "rotated-away-token"
            fake.authenticated = False
            fake.approve = False
            await fake.drop_channel()
            await asyncio.sleep(0.8)
            running = bridge.running
            await bridge.stop()
            bus.stop()
            await task
            return running, fake, emitted

    running, fake, emitted = asyncio.run(scenario())
    assert running is False
    # Старт и одна попытка — дальше мост не навязывается.
    assert fake.tcp_connections == 2
    denied = [event for event in emitted
              if event.type == "AvatarDisconnected"
              and event.payload.get("reason") == "access denied"]
    assert len(denied) == 1
    assert "denied" in capsys.readouterr().out


def test_a_frame_refused_by_another_plugin_keeps_the_channel(tmp_path, capsys):
    """Другой плагин (например, лип-синк) держит рот: только один плагин
    может двигать параметр, VTS отвечает ошибкой 454 (ErrorID.cs). Раньше
    любой такой отказ рвал живой канал и запускал переподключение —
    каждые три секунды, пока сосед не отпустит рот. Теперь канал живёт,
    отказ назойливым не становится, а кадры проходят, как только
    параметр освободился."""
    async def scenario():
        async with fake_vts(held_parameters={"MouthOpen"}) as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit, tick_s=0.02, transition_s=0.05,
                refusal_quiet_s=5.0)
            await bridge.start()
            await bus.publish(new_event(
                "AvatarMoodCommand", payload={"mood": "joy"}))   # с ртом
            await asyncio.sleep(0.5)
            refused, connections = fake.refusals, fake.tcp_connections
            running, lost = bridge.running, [event for event in emitted
                                              if event.type == "AvatarDisconnected"]
            warnings = capsys.readouterr().out.count("refused the frame")
            # Сосед отпустил рот
            fake.held_parameters.clear()
            await asyncio.sleep(0.15)
            accepted = len(fake.injections)
            await bridge.stop()
            bus.stop()
            await task
            return (running, lost, connections, refused, warnings, accepted)

    running, lost, connections, refused, warnings, accepted = \
        asyncio.run(scenario())
    assert running is True and lost == []
    assert connections == 1             # канал не переподключали
    assert refused >= 3                 # кадры с ртом отклонялись
    assert warnings == 1                # предупреждение — одно, не на кадр
    assert accepted >= 1                # рот освободился — кадры прошли


def test_a_missing_parameter_makes_the_bridge_reread_the_model(tmp_path):
    """В VTS сменили модель, и параметра (FaceAngry) в ней нет: VTS
    отвечает ошибкой 453. Это не обрыв: мост перечитывает список
    параметров и дальше шлёт кадры без пропавшего."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit, tick_s=0.02, transition_s=0.05,
                refusal_quiet_s=0.1)
            await bridge.start()
            fake.parameters.remove("FaceAngry")       # сменили модель
            await bus.publish(new_event(
                "AvatarMoodCommand", payload={"mood": "annoyance"}))
            await asyncio.sleep(0.6)
            running = bridge.running
            lost = [event for event in emitted
                    if event.type == "AvatarDisconnected"]
            lists = [message for message in fake.requests
                     if message["messageType"] == "InputParameterListRequest"]
            injected = [value["id"]
                        for payload in fake.injections
                        for value in payload["parameterValues"]]
            await bridge.stop()
            bus.stop()
            await task
            return (running, lost, len(lists), fake.refusals, injected)

    running, lost, lists, refusals, injected = asyncio.run(scenario())
    assert running is True and lost == []
    assert lists == 2                   # на старте и после отказа
    assert refusals == 1                # дальше — без пропавшего
    assert injected and "FaceAngry" not in injected


def test_avatar_demo_cli_plays_all_reactions_and_exits_cleanly(
        tmp_path, monkeypatch, capsys):
    """Весь путь --avatar-demo: флаги → auth → кадры → выход 0.

    VTS — фейковый, на отдельном потоке; project_root подменён на
    tmp_path, поэтому реальный data/ не трогается.
    """
    from neuro import __main__ as cli
    import neuro.avatar.demo as demo_module

    real_run_demo = demo_module.run_demo

    async def fast_run_demo(client, **kwargs):
        kwargs.setdefault("seconds_per_mood", 0.1)
        kwargs.setdefault("tick_s", 0.02)
        kwargs.setdefault("transition_s", 0.05)
        return await real_run_demo(client, **kwargs)

    monkeypatch.setattr(demo_module, "run_demo", fast_run_demo)
    monkeypatch.setattr(cli, "project_root", lambda: tmp_path)

    with _FakeVTSThread() as fake:
        monkeypatch.setattr(
            sys, "argv", ["neuro", "--avatar-demo", "--vts-url", fake.url])
        code = cli.main()

    assert code == 0
    assert fake.issued_tokens == 1
    frames = [_frame_values(payload) for payload in fake.injections]
    assert max(frame.get("MouthSmile", 0.0) for frame in frames) > 0.5
    assert max(frame.get("MouthOpen", 0.0) for frame in frames) > 0.5
    # Злость: брови опущены (Brows 0) и прищур — обе читаются на модели.
    assert max(frame.get("FaceAngry", 0.0) for frame in frames) > 0.5
    assert min(frame.get("Brows", 0.5) for frame in frames) < 0.1
    assert max(frame.get("Brows", 0.0) for frame in frames) > 0.9
    assert min(frame.get("EyeOpenLeft", 1.0) for frame in frames) < 0.5
    token_file = tmp_path / "data" / "avatar" / "vtube_studio_token.json"
    saved = json.loads(token_file.read_text(encoding="utf-8"))
    assert saved["token"] == fake.token
    output = capsys.readouterr().out
    assert '"AvatarDemo"' in output
    assert '"mood": "joy"' in output


# ─── Руки: маркеры жестов и кастомные параметры ───

@pytest.mark.parametrize("text, clean, gesture", [
    ("Смотри! [помахать]", "Смотри!", "помахать"),
    ("[сердечко] и [поднять руки]", "и", "поднять руки"),
    ("[ПОМАХАТЬ]", "", "помахать"),
    ("маркер [поднять_руки] в скобках", "маркер в скобках",
     "поднять руки"),
    ("Просто слова без жеста", "Просто слова без жеста", None),
    ("Не маркер [кувырок]", "Не маркер [кувырок]", None),
])
def test_gesture_markers_are_commands_to_the_hands(text, clean, gesture):
    shown, name = cut_gesture_marker(text)

    assert shown == clean
    assert name == gesture


def _instant_hands():
    """Руки с подтверждёнными параметрами и ручными часами."""
    now = [100.0]
    hands = Hands(clock=lambda: now[0])
    hands.created = frozenset(HAND_PARAMETERS)
    return hands, now


def test_gesture_runs_then_parks():
    """Жест: первый кадр — нейтраль (плавный вход), середина — рука
    поднята, после конца — один кадр нулей, дальше молчание."""
    hands, now = _instant_hands()

    hands.trigger("помахать")
    first = hands.frame()
    assert first and all(value == 0.0 for value in first.values())

    now[0] += 1.0
    values = hands.frame()
    assert values["HandRightY"] == pytest.approx(0.9, abs=0.01)
    assert values["HandRightOpen"] == pytest.approx(1.0, abs=0.01)

    now[0] += 2.0
    rest = hands.frame()
    assert rest and all(value == 0.0 for value in rest.values())

    now[0] += 0.2
    assert hands.frame() == {}


def test_unknown_gesture_name_changes_nothing():
    hands, _ = _instant_hands()

    hands.trigger("кувырок")

    assert hands.frame() == {}


def test_hands_create_parameters_and_confirm_the_list(tmp_path):
    """После аутентификации руки создают свои параметры и берут в
    кадры только те, что VTS подтвердил списком параметров."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            await client.connect()
            await client.authenticate()
            hands = Hands()
            listing = await hands.ensure_parameters(client)
            await client.close()
            return fake, hands, listing

    fake, hands, listing = asyncio.run(scenario())

    created = [request for request in fake.requests
               if request.get("messageType") == "ParameterCreationRequest"]
    assert len(created) == len(HAND_PARAMETERS)
    assert hands.created == frozenset(HAND_PARAMETERS)
    assert {item["name"] for item in listing["customParameters"]} == (
        set(HAND_PARAMETERS))


def test_hands_stay_silent_without_confirmed_parameters(tmp_path):
    """VTS не создал параметры (старая версия, лимит плагинов): модуль
    молчит — несуществующий параметр в инъекции рвёт канал."""
    async def scenario():
        async with fake_vts(reject_custom_params=True) as fake:
            client = _client(fake, tmp_path)
            await client.connect()
            await client.authenticate()
            hands = Hands()
            await hands.ensure_parameters(client)
            await client.close()
            return hands

    hands = asyncio.run(scenario())

    hands.trigger("помахать")
    assert hands.created == frozenset()
    assert hands.frame() == {}


def test_her_gesture_moves_the_hands(tmp_path):
    """Маркер жеста из реплики — команда рукам: параметры созданы на
    старте моста, во время жеста значения рук едут в тех же инъекциях;
    до команды рук в кадрах нет."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)
            emitted = []

            async def emit(event):
                emitted.append(event)

            bridge = AvatarBridge(
                client, bus=bus, emit=emit,
                tick_s=0.02, transition_s=0.05)
            await bridge.start()
            await asyncio.sleep(0.1)
            before = list(fake.injections)
            await bus.publish(new_event(
                "AvatarGestureCommand", payload={"gesture": "помахать"}))
            await asyncio.sleep(0.3)
            await bridge.stop()
            bus.stop()
            await task
            return fake, before

    fake, before = asyncio.run(scenario())

    assert len([request for request in fake.requests
                if request.get("messageType") == "ParameterCreationRequest"]
               ) == len(HAND_PARAMETERS)
    assert all(
        not any(item["id"].startswith("Hand")
                for item in payload.get("parameterValues") or [])
        for payload in before)
    frames = [_frame_values(payload) for payload in fake.injections]
    assert max(frame.get("HandRightY") or 0.0 for frame in frames) > 0.5


def test_a_gesture_with_an_unknown_name_moves_nothing(tmp_path):
    """Модель написала не маркер жеста, а что-то своё: мост не падает,
    рук в инъекциях нет."""
    async def scenario():
        async with fake_vts() as fake:
            client = _client(fake, tmp_path)
            bus = EventBus()
            task = asyncio.create_task(bus.run())
            await asyncio.sleep(0)

            async def emit(event):
                pass

            bridge = AvatarBridge(
                client, bus=bus, emit=emit,
                tick_s=0.02, transition_s=0.05)
            await bridge.start()
            await asyncio.sleep(0.1)
            await bus.publish(new_event(
                "AvatarGestureCommand", payload={"gesture": "кувырок"}))
            await asyncio.sleep(0.3)
            await bridge.stop()
            bus.stop()
            await task
            return fake

    fake = asyncio.run(scenario())

    assert all(
        not any(item["id"].startswith("Hand")
                for item in payload.get("parameterValues") or [])
        for payload in fake.injections)
