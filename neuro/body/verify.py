"""neuro.body.verify — контракт Verify (Phase 1, §3, §4).

Цикл §4: ACT → WAIT → OBSERVE AGAIN → VERIFY.
    expectation → verify(expectation, baseline) → verdict
Verdict ∈ {MATCHED, PARTIAL, NO_CHANGE, UNEXPECTED}.

Diff — чистая функция (downscale + grayscale + ImageChops).
Capture — инъекция: тесты идут на синтетических кадрах.
Verifier эмитит VerificationCompleted через переданный emit.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from enum import Enum
from typing import Literal

from PIL import Image, ImageChops, ImageOps
from pydantic import BaseModel, ConfigDict

from neuro.core.events import Event, Priority, new_event

Box = tuple[int, int, int, int]
WORK_SIZE = (320, 180)
LEAK_THRESHOLD = 0.05
FLOOR = 0.0002


class VerifyVerdict(str, Enum):
    MATCHED = "matched"
    PARTIAL = "partial"
    NO_CHANGE = "no_change"
    UNEXPECTED = "unexpected"


class Expectation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["change", "no_change"] = "change"
    region: Box | None = None
    min_changed: float = 0.001
    timeout_s: float = 1.5
    poll_interval_s: float = 0.15
    tolerance: int = 24


class VerifyResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    verdict: VerifyVerdict
    changed_in: float
    changed_out: float
    polls: int
    elapsed_s: float


# ─── Чистый diff ───


def _prep(img: Image.Image) -> Image.Image:
    g = ImageOps.grayscale(img.convert("RGB"))
    if g.size != WORK_SIZE:
        g = g.resize(WORK_SIZE)
    return g


def diff_stats(
    before: Image.Image,
    after: Image.Image,
    region: Box | None = None,
    tolerance: int = 24,
) -> tuple[float, float]:
    """Доля изменившихся пикселей: (внутри региона, вне региона)."""
    b = _prep(before)
    a = _prep(after)
    diff = ImageChops.difference(b, a)
    hist = diff.histogram()

    w, h = WORK_SIZE
    if region is None:
        changed = sum(hist[tolerance + 1:]) / (w * h)
        return changed, 0.0

    sx, sy = w / before.size[0], h / before.size[1]
    x0 = max(0, min(w - 1, int(region[0] * sx)))
    y0 = max(0, min(h - 1, int(region[1] * sy)))
    x1 = max(x0 + 1, min(w, int(region[2] * sx)))
    y1 = max(y0 + 1, min(h, int(region[3] * sy)))

    region_px = diff.crop((x0, y0, x1, y1))
    r_hist = region_px.histogram()
    in_area = (x1 - x0) * (y1 - y0)
    changed_in = sum(r_hist[tolerance + 1:]) / in_area

    total_changed = sum(hist[tolerance + 1:])
    out_area = w * h - in_area
    changed_out = max(0.0, total_changed - sum(r_hist[tolerance + 1:])) / out_area
    return changed_in, changed_out


# ─── Verifier ───


class Verifier:
    """Polling над диффом. Захват — в to_thread, ожидание — asyncio.sleep."""

    def __init__(
        self,
        capture: Callable[[], Image.Image],
        emit: Callable[[Event], object] | None = None,
    ) -> None:
        self._capture = capture
        self._emit = emit

    async def verify(
        self, expectation: Expectation, baseline: Image.Image,
    ) -> VerifyResult:
        start = time.monotonic()
        polls = 0
        last = (0.0, 0.0)

        while True:
            after = await asyncio.to_thread(self._capture)
            polls += 1
            last = diff_stats(baseline, after, expectation.region,
                              expectation.tolerance)
            verdict = self._classify(expectation, *last)
            if verdict is not None:
                return await self._finish(expectation, verdict, *last, polls, start)
            if time.monotonic() - start >= expectation.timeout_s:
                verdict = self._timeout_verdict(expectation, *last)
                return await self._finish(expectation, verdict, *last, polls, start)
            await asyncio.sleep(expectation.poll_interval_s)

    def _classify(self, e, cin, cout):
        if e.kind == "no_change":
            if cin > e.min_changed or cout > LEAK_THRESHOLD:
                return VerifyVerdict.UNEXPECTED
            return None
        if cin >= e.min_changed:
            if e.region is not None and cout >= LEAK_THRESHOLD:
                return VerifyVerdict.UNEXPECTED
            return VerifyVerdict.MATCHED
        return None

    def _timeout_verdict(self, e, cin, cout):
        if e.kind == "no_change":
            return VerifyVerdict.MATCHED
        if cout >= LEAK_THRESHOLD:
            return VerifyVerdict.UNEXPECTED
        if cin <= FLOOR:
            return VerifyVerdict.NO_CHANGE
        return VerifyVerdict.PARTIAL

    async def _finish(self, e, verdict, cin, cout, polls, start):
        result = VerifyResult(
            verdict=verdict, changed_in=cin, changed_out=cout,
            polls=polls, elapsed_s=time.monotonic() - start,
        )
        if self._emit is not None:
            maybe = self._emit(new_event(
                "VerificationCompleted",
                payload={"verdict": verdict.value,
                         "changed_in": round(cin, 5),
                         "changed_out": round(cout, 5),
                         "kind": e.kind},
                priority=Priority.P2_TASK,
            ))
            if asyncio.iscoroutine(maybe):
                await maybe
        return result