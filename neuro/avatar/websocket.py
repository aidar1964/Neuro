"""neuro.avatar.websocket — транспорт к API VTube Studio на библиотеке
websockets (решение создателя 2026-11-28: самописный RFC-клиент бросал
код причины закрытия, поэтому было не видно, ПОЧЕМУ VTube Studio рвёт
канал; у библиотеки — проверенный годами handshake, кадры, пинг-понг и
коды закрытия).

Без TLS, subprotocols не требуют — VTS их не использует, а `wss://` и
удалённые хосты запрещены политикой аватара (parse_local_url в
vtube_studio.py).
"""
from __future__ import annotations

import asyncio

from websockets.asyncio.client import connect
from websockets.exceptions import (
    ConnectionClosed,
    ConnectionClosedOK,
    InvalidHandshake,
)

MAX_MESSAGE_BYTES = 4 * 1024 * 1024


class WebSocketError(RuntimeError):
    """WebSocket-канал не работает."""


class WebSocketClosed(WebSocketError):
    """Сервер закрыл соединение. code — RFC-код причины, если сервер
    его назвал (1000 — штатно, 1008 — политика, 1011 — ошибка у него)."""

    def __init__(self, message: str, *, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class WebSocketProtocolError(WebSocketError):
    """Сервер нарушил формат кадров или handshake."""


def _close_details(exc: ConnectionClosed) -> tuple[str, int | None]:
    """Кто закрыл канал и почему. «closed locally» НЕ значит «виновник
    наш»: библиотека шлёт close сама, когда сервер нарушил протокол —
    1002 (кривой кадр от VTS), 1007 (невалидный UTF-8), 1009 (сообщение
    больше max_size); 1011 (таймаут пинга) с выключенными пингами быть
    не должно, а появился — значит, пинг где-то остался. Кто был
    первым, показывает rcvd_then_sent."""
    who = {True: "peer first", False: "we first", None: "n/a"}[
        exc.rcvd_then_sent]
    rcvd, sent = exc.rcvd, exc.sent
    if rcvd is not None:
        reason = f", {rcvd.reason}" if rcvd.reason else ""
        return (f"closed by VTube Studio (code {rcvd.code}{reason}) "
                f"[{who}]", rcvd.code)
    if sent is not None:
        reason = f", {sent.reason}" if sent.reason else ""
        return (f"closed locally (code {sent.code}{reason}) [{who}]",
                sent.code)
    return f"closed without a close frame [{who}]", None


class WebSocket:
    """Один локальный канал: текстовые сообщения, пинги и close берёт
    на себя библиотека. Свои пинги клиент не шлёт: VTS сам пингует
    плагин раз в минуту и даёт секунду на ответ — нет ответа, закрывает
    канал кодом 1002 (живой провод 2026-11-30). На его пинги библиотека
    отвечает сама на уровне кадров, если цикл событий жив."""

    def __init__(self, connection) -> None:
        self._connection = connection
        self._closed = False
        self._send_lock = asyncio.Lock()

    @property
    def closed(self) -> bool:
        return self._closed

    async def send_text(self, text: str) -> None:
        if self.closed:
            raise WebSocketClosed("websocket is closed")
        async with self._send_lock:
            try:
                await self._connection.send(text)
            except ConnectionClosed as exc:
                self._closed = True
                message, code = _close_details(exc)
                raise WebSocketClosed(message, code=code) from None

    async def recv_text(self) -> str:
        try:
            message = await self._connection.recv()
        except ConnectionClosed as exc:
            self._closed = True
            message, code = _close_details(exc)
            raise WebSocketClosed(message, code=code) from None
        if isinstance(message, bytes):
            try:
                message = message.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise WebSocketProtocolError(
                    f"message is not UTF-8: {exc}") from None
        return message

    async def close(self, *, timeout: float | None = None) -> None:
        """Закрыть канал. timeout короче обычного — когда канал и так
        потерян и ждёт переподключения: вежливое закрытие ждёт ответа
        VTS до close_timeout (5 с), а зависший VTS не ответит, и каждая
        попытка вернуть лицо стоила бы лишних пяти секунд."""
        already_closed = self._closed
        self._closed = True
        if already_closed:
            return
        if timeout is not None:
            self._connection.close_timeout = timeout
        try:
            await self._connection.close()
        except (ConnectionClosed, OSError):
            pass


async def open_websocket(
    host: str, port: int, path: str, *, timeout: float,
) -> WebSocket:
    try:
        connection = await connect(
            f"ws://{host}:{port}{path}",
            open_timeout=timeout,
            # Свои пинги не нужны: живость канала проверяет сам VTS —
            # пинг раз в минуту, секунда на ответ, иначе close 1002
            # (живой провод 2026-11-30). На наш пинг он отвечает pong'ом
            # за миллисекунду, так что подозрение от 2026-11-28 «VTS не
            # отвечает на пинги» было неверным: канал рвался не из-за
            # наших пингов, а из-за пропущенного ответа на его пинг.
            ping_interval=None,
            close_timeout=5.0,
            max_size=MAX_MESSAGE_BYTES,
            # Сжатие тоже выключено: старый самописный клиент его не
            # предлагал, и без него канал живёт (провод 2026-11-30 —
            # семь минут без разрывов).
            compression=None,
        )
    except (OSError, asyncio.TimeoutError, InvalidHandshake) as exc:
        raise WebSocketError(
            f"handshake with {host}:{port} failed: {exc}") from None
    return WebSocket(connection)
