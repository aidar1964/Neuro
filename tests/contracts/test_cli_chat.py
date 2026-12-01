"""Contract tests: команда --chat (переписка в терминале).

Только разбор аргументов: никаких моделей, экрана и настоящих прогонов.
"""
from __future__ import annotations

import sys

import pytest

from neuro.__main__ import _build_parser, main


def test_chat_flag_parses_alone():
    args = _build_parser().parse_args(["--chat"])

    assert args.chat is True
    assert args.task is None
    assert args.scenario is None


def test_chat_is_off_by_default():
    args = _build_parser().parse_args(["--task", "посчитай 25*4"])

    assert args.chat is False


@pytest.mark.parametrize("argv, message", [
    (["--chat", "--task", "цель"], "cannot be combined"),
    (["--chat", "--scenario", "notepad"], "cannot be combined"),
    (["--chat", "--plan-only"], "require --task"),
    (["--chat", "--keep-model", "5"], "require --task"),
    (["--chat", "--eyes", "ocr"], "--eyes requires --scenario"),
])
def test_chat_flag_rules_are_enforced_before_anything_starts(
        monkeypatch, capsys, argv, message):
    """Переписка не смешивается с задачей и сценарием: ошибка до старта —
    без экрана, без модели и без записи в журнал."""
    monkeypatch.setattr(sys, "argv", ["neuro", *argv])

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 2
    assert message in capsys.readouterr().err
