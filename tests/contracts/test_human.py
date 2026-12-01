"""Contract tests: human/cursor + human/typing (чистая математика)."""
from __future__ import annotations

import random

from neuro.body.human.cursor import CursorProfile, plan_movement
from neuro.body.human.typing import TypingProfile, plan_typing


# ── cursor ──

def test_plan_ends_exactly_at_target():
    rng = random.Random(42)
    for _ in range(20):
        plan = plan_movement((10, 10), (700, 400),
                             CursorProfile(overshoot_prob=0.5), rng)
        assert plan[-1][0] == (700, 400)


def test_plan_is_not_a_straight_line():
    rng = random.Random(1)
    plan = plan_movement((0, 0), (1000, 500),
                         CursorProfile(curvature=0.3), rng)
    points = [p for p, _ in plan]
    off_line = [p for p in points if abs(p[1] - p[0] / 2) > 5]
    assert len(off_line) > len(points) // 3


def test_plan_short_distance_is_instant():
    plan = plan_movement((100, 100), (101, 100),
                         CursorProfile(), random.Random(0))
    assert plan == [((101, 100), 0.0)]


def test_plan_deterministic_with_seed():
    a = plan_movement((0, 0), (500, 300), CursorProfile(), random.Random(7))
    b = plan_movement((0, 0), (500, 300), CursorProfile(), random.Random(7))
    assert a == b


def test_plan_timing_sums_to_reasonable_duration():
    rng = random.Random(3)
    prof = CursorProfile(min_duration_s=0.2, max_duration_s=0.5)
    plan = plan_movement((0, 0), (100, 100), prof, rng)
    total = sum(dt for _, dt in plan)
    assert 0.1 <= total <= 1.2


# ── typing ──

def test_plan_length_matches_text():
    plan = plan_typing("привет", TypingProfile(), random.Random(0))
    assert len(plan) == 6
    assert "".join(c for c, _ in plan) == "привет"


def test_plan_empty_text():
    assert plan_typing("", TypingProfile(), random.Random(0)) == []


def test_plan_pauses_after_punctuation():
    prof = TypingProfile(cps_base=10.0, cps_jitter=0.0,
                         pause_after_dot=0.5, pause_after_comma=0.3)
    plan = plan_typing("a.b,c", prof, random.Random(0))
    base = 0.1
    # plan = [("a", pre), (".", base), ("b", base+0.5), (",", base), ("c", base+0.3)]
    assert abs(plan[2][1] - (base + 0.5)) < 1e-9
    assert abs(plan[4][1] - (base + 0.3)) < 1e-9
    assert plan[2][1] > plan[4][1]


def test_plan_deterministic_with_seed():
    a = plan_typing("тест", TypingProfile(), random.Random(42))
    b = plan_typing("тест", TypingProfile(), random.Random(42))
    assert a == b


def test_plan_first_char_has_pre_type_pause():
    plan = plan_typing("abc",
                       TypingProfile(pre_type_pause_range=(0.1, 0.2)),
                       random.Random(0))
    assert 0.1 <= plan[0][1] <= 0.2