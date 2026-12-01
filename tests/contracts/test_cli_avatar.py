"""Contract tests: флаги аватара (VTube Studio).

Только разбор аргументов: никакого VTS, экрана и записи в журнал.
"""
from __future__ import annotations

import sys

import pytest

from neuro.__main__ import _build_parser, main


def test_avatar_flags_parse_with_the_scenario():
    args = _build_parser().parse_args(
        ["--scenario", "notepad", "--avatar",
         "--vts-url", "ws://127.0.0.1:9000"])

    assert args.avatar is True
    assert args.avatar_demo is False
    assert args.vts_url == "ws://127.0.0.1:9000"


def test_avatar_demo_parses_without_a_scenario():
    args = _build_parser().parse_args(["--avatar-demo"])

    assert args.avatar_demo is True
    assert args.scenario is None
    assert args.vts_url is None


def test_default_address_is_the_port_of_this_machine():
    """Адрес по умолчанию — 3431 (слова создателя 2026-12-01: надоело
    каждый раз ставить флаг --vts-url). У самого VTube Studio
    стандартный 8001 — любой локальный порт по-прежнему принимается."""
    from neuro.avatar.vtube_studio import (
        DEFAULT_URL,
        VtubeStudioClient,
        parse_local_url,
    )

    assert DEFAULT_URL == "ws://127.0.0.1:3431"
    assert VtubeStudioClient().url == DEFAULT_URL
    assert parse_local_url("ws://localhost") == ("localhost", 3431, "/")
    assert parse_local_url("ws://127.0.0.1:8001") == ("127.0.0.1", 8001, "/")


@pytest.mark.parametrize("argv, message", [
    (["--avatar"], "--avatar requires"),
    (["--avatar-demo", "--chat"], "--avatar-demo cannot be combined"),
    (["--avatar-demo", "--avatar", "--scenario", "notepad"],
     "--avatar-demo cannot be combined"),
    (["--vts-url", "ws://127.0.0.1:8001"], "--vts-url requires"),
    (["--avatar", "--scenario", "notepad",
      "--vts-url", "ws://example.com:8001"], "local only"),
    (["--avatar", "--scenario", "notepad",
      "--vts-url", "wss://127.0.0.1:8001"], "ws://"),
])
def test_avatar_flag_rules_are_enforced_before_boot(
        monkeypatch, capsys, argv, message):
    """Неверные флаги — ошибка до runtime, лога и запуска приложений."""
    monkeypatch.setattr(sys, "argv", ["neuro", *argv])

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 2
    assert message in capsys.readouterr().err
