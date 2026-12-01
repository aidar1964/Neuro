"""Contract tests: команда --task (свободная задача своими словами).

Только разбор аргументов: никаких моделей, экрана и настоящих прогонов.
"""
from __future__ import annotations

import sys

import pytest

from neuro.__main__ import _build_parser, main


def test_task_goal_parses_with_its_options():
    args = _build_parser().parse_args(
        ["--task", "открой блокнот и напиши привет",
         "--plan-only", "--keep-model", "5", "--eyes", "vision"])

    assert args.task == "открой блокнот и напиши привет"
    assert args.plan_only is True
    assert args.keep_model == 5
    assert args.eyes == "vision"
    assert args.scenario is None


def test_task_defaults_unload_the_model_and_execute_the_plan():
    args = _build_parser().parse_args(["--task", "посчитай 25*4"])

    assert args.plan_only is False
    assert args.keep_model == 0
    assert args.eyes is None
    assert args.gpu is None


def test_gpu_flag_parses_as_a_video_card_share():
    args = _build_parser().parse_args(
        ["--task", "посчитай 25*4", "--gpu", "0.8"])

    assert args.gpu == 0.8


@pytest.mark.parametrize("argv, message", [
    (["--task", "цель", "--scenario", "notepad"], "cannot be combined"),
    (["--plan-only"], "require --task"),
    (["--keep-model", "5"], "require --task"),
    (["--task", "цель", "--keep-model", "-1"], "0 or more minutes"),
    (["--gpu", "0.8"], "--gpu requires --task or --chat"),
    (["--task", "цель", "--gpu", "1.5"], "between 0.0 and 1.0"),
    (["--eyes", "ocr"], "--eyes requires --scenario"),
    (["--task", "цель", "--url", "https://example.com"],
     "--url/--expect-text require"),
])
def test_task_flag_rules_are_enforced_before_anything_starts(
        monkeypatch, capsys, argv, message):
    """Несовместимые флаги — ошибка до старта: без экрана, без модели и
    без записи в журнал."""
    monkeypatch.setattr(sys, "argv", ["neuro", *argv])

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 2
    assert message in capsys.readouterr().err
