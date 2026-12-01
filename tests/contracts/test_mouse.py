"""Contract tests для Mouse. Без pynput, без дисплея, без Win32."""
from __future__ import annotations

import asyncio

import pytest

from neuro.body.mouse import Mouse, make_mouse_executor
from neuro.body.sandbox import Action, ActionType
from tests.contracts.fakes import FakeMouseController


def _mapper(name: str) -> str:
    return f"Button.{name}"


def _mouse(controller=None, seed=1) -> Mouse:
    return Mouse(controller or FakeMouseController(start=(0, 0)),
                 seed=seed, button_mapper=_mapper)


def test_move_to_lands_at_target():
    c = FakeMouseController(start=(0, 0))
    asyncio.run(_mouse(c).move_to(800, 450))
    assert c.position == (800, 450)
    assert len(c.moves) >= 10


def test_click_with_coords_moves_then_clicks():
    c = FakeMouseController(start=(100, 100))
    asyncio.run(_mouse(c).click(200, 200))
    assert c.position == (200, 200)
    assert c.presses == ["Button.left"]
    assert c.releases == ["Button.left"]


def test_click_right_button():
    c = FakeMouseController(start=(0, 0))
    asyncio.run(_mouse(c).click(10, 10, button="right"))
    assert "Button.right" in c.presses[0]


def test_click_unknown_button_raises():
    def strict_mapper(name):
        if name not in ("left", "right", "middle"):
            raise ValueError(f"unknown mouse button: {name!r}")
        return f"Button.{name}"

    m = Mouse(FakeMouseController(), button_mapper=strict_mapper)
    with pytest.raises(ValueError, match="unknown mouse button"):
        asyncio.run(m.click(10, 10, button="middle-back-side"))




def test_executor_routes_move_and_click():
    c = FakeMouseController(start=(0, 0))
    exec_fn = make_mouse_executor(_mouse(c))
    asyncio.run(exec_fn(Action(type=ActionType.MOUSE_MOVE, x=300, y=200)))
    assert c.position == (300, 200)
    asyncio.run(exec_fn(Action(type=ActionType.MOUSE_CLICK, x=300, y=200)))
    assert c.releases


def test_executor_rejects_wrong_action():
    exec_fn = make_mouse_executor(_mouse())
    with pytest.raises(ValueError, match="non-mouse action"):
        asyncio.run(exec_fn(Action(type=ActionType.SCREEN_CAPTURE)))
    with pytest.raises(ValueError, match="non-mouse action"):
        asyncio.run(exec_fn(Action(type=ActionType.KEY_TYPE, char="a")))


def test_executor_requires_coordinates():
    exec_fn = make_mouse_executor(_mouse())
    with pytest.raises(ValueError, match="requires x and y"):
        asyncio.run(exec_fn(Action(type=ActionType.MOUSE_CLICK)))