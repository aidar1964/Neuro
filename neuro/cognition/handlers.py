"""neuro.cognition.handlers — реестр обработчиков шагов плана calculator.

Разложение live-сценария Phase 1/2 на шаги плана (Phase 3, §30): план
декларативен, сложность живёт здесь. Каждый обработчик — detect-then-act
(идемпотентен), что делает возобновление плана безопасным. Имена
ScenarioStep-событий сохранены прежними (регрессия по событиям).

Live-only ветки вызывают win32-помощники через namespace калькулятора
(calc.*), чтобы monkeypatch в тестах продолжал работать.
"""
from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from neuro.body.display_ocr import DisplayOcrError, TesseractDisplayReader
from neuro.body.locator import Target
from neuro.body.sandbox import Action, ActionType
from neuro.body.verify import Expectation
from neuro.cognition.plan import Plan, Step
from neuro.scenarios import calculator as calc
from neuro.scenarios.base import (
    ScenarioContext,
    ScenarioError,
    ScenarioPreempted,
)

_DEBUG_DISPLAY_DIR = (
    Path(__file__).resolve().parents[2] / "data" / "debug_display")


@dataclass
class HandlerContext:
    """Всё, что нужно обработчику шага: контекст сценария + режим глаз.

    Executor работает с hc утиной типизацией (emit_event/preemption_
    check/frustration_getter) — поэтому они продублированы делегатами.
    """

    ctx: ScenarioContext
    eyes: str = "uia"
    display_reader: TesseractDisplayReader | None = None
    live: bool = False
    frustration_getter: Any = None  # Callable[[], float] | None (§11.1)
    vision_viewer: Any = None  # VisionViewer | None (--vision-live)

    async def emit_event(self, type_: str, **payload) -> None:
        await self.ctx.emit_event(type_, **payload)

    def preemption_check(self) -> bool:
        check = self.ctx.preemption_check
        return bool(check and check())

    def frustration(self) -> float:
        if self.frustration_getter is None:
            return 0.0
        return float(self.frustration_getter())


async def _locate_fg(ctx: ScenarioContext, target: Target):
    fg = getattr(ctx.find, "find_in_foreground", None)
    if fg is None:
        return await ctx.locate(target)
    return await asyncio.to_thread(fg, target)


async def _read_fg(ctx: ScenarioContext, target: Target) -> str | None:
    fg = getattr(ctx.find, "read_text_in_foreground", None)
    if fg is None:
        return await ctx.read(target)
    return await asyncio.to_thread(fg, target)


async def _toggle_fg(ctx: ScenarioContext, target: Target) -> bool | None:
    fn = getattr(ctx.find, "read_toggle_in_foreground", None)
    if fn is None:
        return None
    return await asyncio.to_thread(fn, target)


async def _click_fg(ctx: ScenarioContext, target: Target,
                    expectation: Expectation, step: str):
    rect = await _locate_fg(ctx, target)
    if rect is None:
        raise ScenarioError(
            f"{step}: target not found in foreground — {target}")
    cx, cy = rect.center
    await ctx.step(Action(type=ActionType.MOUSE_CLICK, x=cx, y=cy),
                   expectation, step)
    return rect


async def _pane_open(ctx: ScenarioContext) -> bool | None:
    rect = await _locate_fg(ctx, calc.TOGGLE_NAV)
    if rect is None:
        return None
    name = (await _read_fg(ctx, calc.TOGGLE_NAV) or "").casefold()
    if "закрыть" in name or "close" in name:
        return True
    if "открыть" in name or "open" in name:
        return False
    return None


async def _trace(ctx: ScenarioContext, moment: str) -> None:
    debug = getattr(ctx.find, "debug_state", None)
    if debug is None:
        return
    state = await asyncio.to_thread(debug)
    await ctx.emit_event("FocusTrace", moment=moment, state=state[:300])


def _expectation(step: Step) -> Expectation:
    return Expectation(region=None, **(step.expectation or {}))


# ─── Обработчики шагов ───


async def h_launch_or_focus(hc: HandlerContext, step: Step) -> None:
    """Приготовленный экземпляр важнее запуска: Win Search создаёт НОВЫЙ
    экземпляр (эмпирика Phase 1), единица угла умирает с экземпляром.
    params.window = {title_words, processes} + params.search_query —
    обобщение для любых задач планера; без window — калькулятор."""
    ctx = hc.ctx
    window_cfg = step.params.get("window")
    search_query = step.params.get("search_query", "калькулятор")

    existing_hwnd = None
    if hc.live:
        if window_cfg:
            existing_hwnd = await asyncio.to_thread(
                calc._find_existing_window,
                tuple(window_cfg["title_words"]),
                tuple(window_cfg.get("processes", ())))
        else:
            existing_hwnd = await asyncio.to_thread(
                calc._find_existing_calculator)
    if existing_hwnd:
        await ctx.emit_event(
            "ExistingWindowFocused", hwnd=int(existing_hwnd))
        focused = False
        for _ in range(10):
            if await calc._focus_window(ctx, existing_hwnd):
                focused = True
                break
            await asyncio.sleep(0.5)
        if not focused:
            raise ScenarioError(
                "focus_existing: cannot focus calculator window")
        await calc._ensure_window_on_screen(ctx, existing_hwnd)
        return

    change = Expectation(region=None)
    await ctx.step(Action(type=ActionType.KEY_PRESS, key="win"),
                   change, "open_search")

    await ctx.emit_step("type_query", "start")
    baseline = ctx.body.snapshot()
    for ch in search_query:
        verdict = await ctx.body.execute(
            Action(type=ActionType.KEY_TYPE, char=ch))
        if not verdict.allowed:
            raise ScenarioError(f"type_query: blocked — {verdict.reason}")
        await asyncio.sleep(0.10)
    await ctx.body.verifier.verify(
        Expectation(region=None, min_changed=0.0001, timeout_s=0.4),
        baseline)
    await ctx.emit_step("type_query", "done")

    await ctx.step(Action(type=ActionType.KEY_PRESS, key="enter"),
                   change, "launch_calculator")
    if hc.live:
        focused = False
        for _ in range(10):
            if window_cfg:
                ok = await calc._ensure_app_focus(
                    ctx, tuple(window_cfg["title_words"]),
                    tuple(window_cfg.get("processes", ())))
            else:
                ok = await calc._ensure_calculator_focus(ctx)
            if ok:
                focused = True
                break
            await asyncio.sleep(0.5)
        if not focused:
            raise ScenarioError(
                "launch_calculator: cannot focus calculator window")
        # Передышка после запуска/фокуса: свежее окно догружается, и
        # первые символы набора терялись (кейс 2026-11-18: лишняя «а»
        # в начале заметки).
        settle = float(step.params.get("settle_seconds", 2.0))
        if settle > 0:
            await asyncio.sleep(settle)


_TYPE_GAP_S = 0.08
URL_TYPE_PACE = 6.0
URL_TYPE_PACE_MAX = 8.0


async def h_type_text(hc: HandlerContext, step: Step) -> None:
    """Набор строки по символам с ОДНОЙ проверкой в конце (слово —
    атомарный шаг: прерывать посреди набранного текста нельзя, §27.1).

    params.window (опционально): live-гвардия фокуса перед набором.
    Живой кейс 2026-11-21: фокус ушёл из браузера в VS Code посреди
    URL — песочница отбила ввод, но план должен сам вернуть окно.

    params.pace (опционально): темп набора, 1.0 = как человек (по
    умолчанию), больше — быстрее. Адресную строку план печатает с
    URL_TYPE_PACE: живой замер 2026-11-23 — 81 символ ссылки шёл 17.3 с
    из 35 с прогона."""
    ctx = hc.ctx
    if hc.live:
        await _ensure_step_window(ctx, step, step.id)
    pace = max(1.0, min(URL_TYPE_PACE_MAX,
                        float(step.params.get("pace", 1.0))))
    keyboard = getattr(ctx.body, "keyboard", None)
    await ctx.emit_step(step.id, "start")
    baseline = ctx.body.snapshot()
    if keyboard is not None:
        keyboard.pace_override = pace
    try:
        for ch in step.params["text"]:
            verdict = await ctx.body.execute(
                Action(type=ActionType.KEY_TYPE, char=ch))
            if not verdict.allowed:
                raise ScenarioError(
                    f"{step.id}: blocked — {verdict.reason}")
            await asyncio.sleep(_TYPE_GAP_S / pace)
    finally:
        if keyboard is not None:
            keyboard.pace_override = None
    await ctx.body.verifier.verify(_expectation(step), baseline)
    await ctx.emit_step(step.id, "done")


async def h_press_key(hc: HandlerContext, step: Step) -> None:
    """Нажать клавишу или сочетание (ctrl+a, delete, esc, ...).

    params.verify=false — для идемпотентной подготовки фокуса (ctrl+l):
    если цель уже в фокусе, экран не меняется, и это не провал.
    Доказательство работы даёт следующий шаг (набор текста проверяем).

    params.window — поднять окно приложения перед нажатием.
    params.only_if_text (вместе с verify=false) — вежливое нажатие:
    только если эта фраза сейчас видна в окне (та же проверка, что у
    verify_text_visible). Любая помеха — шаг пропущен (ScenarioStep
    phase=skipped), план идёт дальше: закрыть чужую вкладку хуже, чем
    оставить свою. Headless шаг с only_if_text пропускается молча.
    """
    ctx = hc.ctx
    if step.params.get("verify", True) is not False:
        if hc.live:
            await _ensure_step_window(ctx, step, step.id)
        await ctx.step(
            Action(type=ActionType.KEY_PRESS, key=step.params["key"]),
            _expectation(step),
            step.id,
        )
        return
    guard = step.params.get("only_if_text")
    if guard is not None:
        await _courtesy_press(hc, step, guard)
        return
    if hc.live:
        await _ensure_step_window(ctx, step, step.id)
    await ctx.emit_step(step.id, "start")
    verdict = await ctx.body.execute(
        Action(type=ActionType.KEY_PRESS, key=step.params["key"]))
    if not verdict.allowed:
        raise ScenarioError(f"{step.id}: blocked — {verdict.reason}")
    await ctx.emit_step(step.id, "done")


async def _courtesy_press(hc: HandlerContext, step: Step,
                          guard: str) -> None:
    """Вежливое нажатие никогда не роняет план: окно поднято и фраза
    видна — нажать; нет окна, OCR не читает, ввод отбила песочница —
    skipped. Headless — skipped без чтения экрана."""
    ctx = hc.ctx
    if not hc.live:
        return
    await ctx.emit_step(step.id, "start")
    allowed = await _courtesy_allows(hc, step, guard)
    if allowed:
        verdict = await ctx.body.execute(
            Action(type=ActionType.KEY_PRESS, key=step.params["key"]))
        allowed = verdict.allowed
    await ctx.emit_step(step.id, "done" if allowed else "skipped")


async def _courtesy_allows(hc: HandlerContext, step: Step,
                           guard: str) -> bool:
    """Окно приложения поднято, и фраза видна в нём — по той же картинке,
    что читает verify_text_visible. Значит, на экране вкладка плана:
    у соседних вкладок в полосе другой текст (заголовки). Чтение
    ненадёжное — вторая попытка, прежде чем уступить."""
    window_cfg = step.params.get("window")
    if not window_cfg:
        return False
    wanted = step.params.get("expect_words") or guard.split()
    for _ in range(2):
        try:
            await _ensure_step_window(hc.ctx, step, step.id)
            words, _, _ = await _read_window_words(window_cfg)
            if (not _missing_words(words, wanted)
                    or _phrase_in_joined(words, guard)):
                # Чтение шло секунду-другую: окно поднимается заново,
                # вплотную перед нажатием.
                await _ensure_step_window(hc.ctx, step, step.id)
                return True
        except Exception:
            return False
    return False


async def h_wait(hc: HandlerContext, step: Step) -> None:
    """Пауза между действиями (загрузка страницы/приложения).

    Отдельный шаг, а не sleep внутри обработчика: ожидание видно в
    плане и в событиях, длительность задаётся данными.
    """
    seconds = float(step.params.get("seconds", 1.0))
    if seconds > 0:
        await asyncio.sleep(seconds)


async def _ensure_step_window(ctx: ScenarioContext, step: Step,
                              label: str) -> None:
    """Live-гвардия: поднять окно приложения перед действием.

    params.window = {title_words, processes} — то же описание, что у
    launch_or_focus и verify_text_visible. Без параметра — no-op.
    """
    window_cfg = step.params.get("window")
    if not window_cfg:
        return
    focused = await calc._ensure_app_focus(
        ctx, tuple(window_cfg["title_words"]),
        tuple(window_cfg.get("processes", ())))
    if not focused:
        raise ScenarioError(f"{label}: cannot focus app window")


async def h_focus_window(hc: HandlerContext, step: Step) -> None:
    """Поднять окно приложения (восстановить/наверх) и подтвердить.

    Отдельный шаг нужен recovery-цепочкам: после потери фокуса план
    возвращает окно до ввода, а не печатает в чужое приложение.
    """
    if not hc.live:
        return
    await _ensure_step_window(hc.ctx, step, step.id)


# Русские буквы-двойники латинских: модель rus+eng на коротком кропе
# читает «Open» как «Ореп» (замер 2026-11-23, приближение блока якоря).
_LOOKALIKES = str.maketrans({
    "а": "a", "в": "b", "е": "e", "к": "k", "м": "m", "н": "h",
    "о": "o", "п": "n", "р": "p", "с": "c", "т": "t", "у": "y",
    "х": "x",
})


def _norm_word(value: str) -> str:
    """Надпись к сравнению: без пробелов, в нижнем регистре, двойники —
    латиницей. Ожидаемая надпись проходит то же преобразование, поэтому
    русские надписи по-прежнему равны себе."""
    import re

    return re.sub(r"\s+", "", value.casefold().translate(_LOOKALIKES))


# Лестница масштабов поиска надписи, от дешёвых к дорогим. Порядок — по
# живым замерам 2026-11-21: на 4K текст кнопки занимает ~72 px, а
# Tesseract читает примерно 12-40 px, поэтому уменьшение важнее
# увеличения: жёлтая кнопка находилась только при 0.35. Полный кадр
# 2.0 стоит ~1.3 с на 4K, 4.0 — 4.4 с, поэтому они идут последними.
LOCATE_SCALES = (2.0, 1.0, 0.5, 0.35, 4.0)

# Приближение блока якоря: текст якоря доводится до этой высоты (px) и
# блок перечитывается. ~24 px — высота, где Tesseract читает уверенно
# (см. _locate_label).
ANCHOR_ZOOM_TEXT_PX = 24.0
# Варианты приближения: (масштаб к ANCHOR_ZOOM_TEXT_PX, обработка) —
# "-lines": ink-Otsu без прямых линий (_strip_lines), "-inkotsu": без
# удаления линий, "": сырой кроп. Замер 2026-11-23 на блоке якоря: сырой
# кроп и ink-Otsu не читают ни одного слова ни в одном масштабе и фильтре
# («ИЕ» вместо «Item 3 Open»), без линий читаются оба.
ANCHOR_ZOOM_PASSES = ((1.0, "-lines"), (0.75, "-lines"),
                      (1.0, "-inkotsu"))
# Линия в приближении: цепочка чернил длиннее 40 px (текст 24 px —
# длиннейший штрих буквы вдвое короче) и тоньше 6 px.
ANCHOR_ZOOM_LINE_PX = 40
ANCHOR_ZOOM_LINE_THICKNESS = 6


def _label_match_score(candidate: str, expected: str) -> int:
    """Насколько OCR-слово похоже на искомую надпись: 3 — точное
    совпадение, 2 — OCR-опечатка, 0 — другое слово.

    Подстрока совпадением НЕ считается: иначе «Activate» выбирает
    «Deactivate»/«Reactivate» с соседней кнопки (тест на приманки
    2026-11-21). Длина обязана отличаться не больше чем на символ —
    так «C1ick» остаётся тем же словом, а «Activate later» — нет.
    """
    import difflib

    if not candidate or not expected:
        return 0
    if candidate == expected:
        return 3
    if len(expected) >= 4 and abs(len(candidate) - len(expected)) <= 1:
        ratio = difflib.SequenceMatcher(None, expected, candidate).ratio()
        if ratio >= 0.78:
            return 2
    return 0


def _bbox_tuple(box) -> tuple[int, int, int, int]:
    if hasattr(box, "x0"):
        return box.x0, box.y0, box.x1, box.y1
    return tuple(box)


def _right_neighbour(words: list[dict], index: int,
                     expected: str | None = None) -> int | None:
    """Ближайшее слово справа на той же строке (индекс) или None.

    expected — если задан, сосед должен ещё и совпадать с этим словом.

    Сосед без буквы и цифры — не сосед: рамка кнопки на бинаризованном
    кадре читается двумя «скобками», «[ Open ]», и каждая кнопка страницы
    выглядела началом длинной надписи «Open ]». Первый, дешёвый проход
    отбрасывал все кнопки, и поиск шёл 34 прохода / 6 с до кадра, где
    скобки не читаются (живой кейс 2026-11-23, восемь карточек).
    """
    x0, y0, x1, y1 = _bbox_tuple(words[index]["bbox"])
    height = max(1, y1 - y0)
    best, best_gap = None, 0
    for other_index, other in enumerate(words):
        if other_index == index:
            continue
        if (expected is not None and _label_match_score(
                _norm_word(other["text"]), expected) < 2):
            continue
        if expected is None and not _letters(other["text"]):
            continue
        ox0, oy0, ox1, oy1 = _bbox_tuple(other["bbox"])
        overlap = min(y1, oy1) - max(y0, oy0)
        if overlap < 0.5 * min(height, max(1, oy1 - oy0)):
            continue
        gap = ox0 - x1
        if -height <= gap < 1.2 * height and ox1 > ox0:
            if best is None or gap < best_gap:
                best, best_gap = other_index, gap
    return best


def _has_right_neighbour(words: list[dict], index: int) -> bool:
    """Справа на той же строке стоит ещё одно слово — значит найденное
    слово лишь часть более длинной надписи («Activate later»).

    Клик по первому слову такой надписи — ложное срабатывание: цель
    «Activate» там не одна (тест на приманки 2026-11-21).
    """
    return _right_neighbour(words, index) is not None


def _anchor_phrase(words: list[dict], anchor: str) -> list[dict] | None:
    """Слова якоря в кадре — вся фраза подряд, или None.

    Якорь — фраза («Item 3»), все слова которой стоят в одной строке
    подряд; совпасть обязано каждое слово, иначе «Item» любой карточки
    сойдёт за нужную. OCR не всегда видит пробел («Item3»): слитное
    слово тоже считается.
    """
    wanted = [_norm_word(part) for part in anchor.split() if part]
    if not wanted:
        return None
    glued = "".join(wanted)
    for index, word in enumerate(words):
        found = _norm_word(word["text"])
        if found == glued:
            return [word]
        if _label_match_score(found, wanted[0]) < 2:
            continue
        chain = [word]
        current = index
        for part in wanted[1:]:
            current = _right_neighbour(words, current, part)
            if current is None:
                break
            chain.append(words[current])
        else:
            return chain
    return None


def _find_anchor(words: list[dict], anchor: str) -> dict | None:
    """Слово, с которого начинается якорь, или None (см. _anchor_phrase)."""
    chain = _anchor_phrase(words, anchor)
    return chain[0] if chain else None


def _anchor_distance(anchor: dict, word: dict) -> tuple:
    """Насколько слово «принадлежит» якорю: меньше — ближе.

    Считает не одно расстояние, а сначала положение относительно якоря:
    в одной строке (надпись поля и кнопка рядом), под ним (заголовок
    карточки над кнопкой), над ним — реже всего. Иначе в широкой строке
    таблицы кнопка соседней строки оказалась бы «ближе» собственной.
    """
    ax0, ay0, ax1, ay1 = _bbox_tuple(anchor["bbox"])
    x0, y0, x1, y1 = _bbox_tuple(word["bbox"])
    height = max(1, min(ay1 - ay0, y1 - y0))
    gap_x = max(x0 - ax1, ax0 - x1, 0)
    if min(ay1, y1) - max(ay0, y0) >= 0.5 * height:
        return (0, gap_x)
    gap_y = max(y0 - ay1, ay0 - y1, 0)
    return (1 if y0 + y1 > ay0 + ay1 else 2, gap_y, gap_x)


# Блок якоря — насколько далеко от якоря может стоять «её» надпись, в
# высотах текста якоря. Замер на живом кадре 2026-11-23 (карточки со
# шрифтом 44 px): кнопка своей карточки — в 1.5 высотах под заголовком,
# кнопка следующего ряда — в 9.
ANCHOR_SIDE = 6.0
ANCHOR_BELOW = 6.0
ANCHOR_ABOVE = 3.0


def _near_anchor(anchor: dict, word: dict) -> bool:
    """Надпись принадлежит блоку якоря (см. ANCHOR_*).

    В одной строке — всегда: строка таблицы бывает шире любого поля.
    Выше или ниже — только внутри поля, иначе это соседний блок: под
    заголовком «Item 3» не прочиталась своя кнопка, ближайшая
    прочитанная — кнопка «Item 7» из ряда ниже, и одно расстояние
    выбирало её (живой кадр 2026-11-23).
    """
    klass, *gaps = _anchor_distance(anchor, word)
    if klass == 0:
        return True
    anchor_box, word_box = _bbox_tuple(anchor["bbox"]), _bbox_tuple(word["bbox"])
    height = max(1.0, min(anchor_box[3] - anchor_box[1],
                          word_box[3] - word_box[1]))
    gap_y, gap_x = gaps
    limit = ANCHOR_ABOVE if klass == 2 else ANCHOR_BELOW
    return gap_y <= limit * height and gap_x <= ANCHOR_SIDE * height


def _anchor_box(anchor: dict) -> tuple[float, float, float, float]:
    """Блок якоря рамкой в координатах слов прохода."""
    ax0, ay0, ax1, ay1 = _bbox_tuple(anchor["bbox"])
    height = max(1.0, ay1 - ay0)
    return (ax0 - ANCHOR_SIDE * height, ay0 - ANCHOR_ABOVE * height,
            ax1 + ANCHOR_SIDE * height, ay1 + ANCHOR_BELOW * height)


def _best_word(words: list[dict], label: str,
               anchor: str | None = None) -> dict | None:
    """Слово, выбранное для клика: точное совпадение всегда выигрывает
    у нечёткого, даже если стоит позже в кадре: страница с похожими
    надписями не должна уводить клик на соседнюю кнопку. Слова с
    соседом справа пропускаются (не кликать первый кусок длинной
    надписи).

    anchor — фраза-ориентир («Item 3»): из одинаковых надписей берётся
    ближайшая к якорю, а не первая в кадре, и только из блока якоря
    (_near_anchor). Якоря в кадре нет — None: кликать не по чему.
    """
    expected = _norm_word(label)
    anchor_word = _find_anchor(words, anchor) if anchor else None
    if anchor and anchor_word is None:
        return None
    exact: list[dict] = []
    fuzzy: list[dict] = []
    for index, word in enumerate(words):
        score = _label_match_score(_norm_word(word["text"]), expected)
        if score < 2 or _has_right_neighbour(words, index):
            continue
        (exact if score == 3 else fuzzy).append(word)
    for group in (exact, fuzzy):
        if not group:
            continue
        if anchor_word is None:
            return group[0]
        near = [word for word in group if _near_anchor(anchor_word, word)]
        if near:
            return min(near, key=lambda word: _anchor_distance(
                anchor_word, word))
    return None


def _word_click_point(words: list[dict], label: str, rect,
                      scale: float, anchor: str | None = None
                      ) -> tuple[int, int] | None:
    """Центр OCR-слова, совпавшего с label, в экранных координатах:
    обратное масштабирование + смещение окна.

    bbox бывает и кортежем, и Rect (зависит от источника слов).
    """
    word = _best_word(words, label, anchor)
    if word is None:
        return None
    x0, y0, x1, y1 = _bbox_tuple(word["bbox"])
    cx = rect.x0 + ((x0 + x1) / 2) / scale
    cy = rect.y0 + ((y0 + y1) / 2) / scale
    return int(round(cx)), int(round(cy))


def _shift_bbox(box, dx: int, dy: int):
    """Сдвинуть bbox (Rect или кортеж) на смещение тайла."""
    if hasattr(box, "x0"):
        from neuro.body.locator import Rect

        return Rect(box.x0 + dx, box.y0 + dy, box.x1 + dx, box.y1 + dy)
    x0, y0, x1, y1 = box
    return (x0 + dx, y0 + dy, x1 + dx, y1 + dy)


def _tile_has_ink(tile, threshold: int = 28) -> bool:
    """Есть ли на фрагменте контраст: пустые области Tesseract пропускает
    вместе с текстом, а OCR-ить их бессмысленно."""
    low, high = tile.convert("L").getextrema()
    return (high - low) > threshold


def _ink_crop(image, inverted: bool = False, pad: int = 16,
              threshold: int = 100):
    """Плотный кроп по «чернилам»: bbox тёмных (или светлых при
    инверсии) пикселей плюс поля.

    Tesseract уверенно читает текст, когда он занимает кадр, и теряет
    его, если рядом много пустоты (живой кейс 2026-11-21: кнопка
    «Activate» не читалась на полном кадре ни в одном PSM и масштабе,
    но читалась на плотном кропе). Возвращает (crop, dx, dy) или None.
    """
    gray = image.convert("L")
    if inverted:
        mask = gray.point(lambda v: 255 if v > 255 - threshold else 0)
    else:
        mask = gray.point(lambda v: 255 if v < threshold else 0)
    box = mask.getbbox()
    if box is None:
        return None
    x0 = max(0, box[0] - pad)
    y0 = max(0, box[1] - pad)
    x1 = min(image.width, box[2] + pad)
    y1 = min(image.height, box[3] + pad)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    return image.crop((x0, y0, x1, y1)), x0, y0


def _ink_regions(image, tolerance: int = 40, row_fraction: float = 0.02,
                 column_fraction: float = 0.2, gap: int = 6,
                 min_height: int = 8, pad: int = 12,
                 max_regions: int = 14) -> list[tuple[int, int, int, int]]:
    """Полосы «чернил»: строки с содержимым, сгруппированные в блоки.

    Tesseract теряет короткий изолированный текст на большом кадре, где
    почти всё — пустая страница (живой кейс 2026-11-21: кнопки
    «Activate» не читались ни в одном PSM ни на одном масштабе, а на
    плотном кропе читались). Сетка тайлов решает это ценой десятков
    проходов OCR; проекция по строкам даёт те же плотные кропы, но
    числом равные блокам содержимого (заголовок, кнопки), а не 24
    ячейкам сетки.

    Пороги заданы ДОЛЯМИ, а не пикселями: рамка окна и полосы прокрутки
    дают единицы «чернил» в каждой строке, и абсолютный порог принял бы
    весь кадр за один блок (проверено на живом кадре). Колонки, залитые
    по всей высоте кадра (вертикальные линии рамки), из границ кропа
    исключаются. Проекции считаются resize-ом в один пиксель — это
    C-скорость, без numpy и без обхода пикселей в Python.
    """
    gray = image.convert("L")
    hist = gray.histogram()
    background = hist.index(max(hist))  # самый частый уровень = фон
    mask = gray.point(
        lambda v: 255 if abs(v - background) > tolerance else 0)

    vertical = [value / 255 for value in
                mask.resize((gray.width, 1), Image.BOX).tobytes()]
    rows = [value / 255 for value in
            mask.resize((1, gray.height), Image.BOX).tobytes()]

    bands: list[tuple[int, int]] = []
    start = None
    blank = 0
    for y, density in enumerate(rows):
        if density > row_fraction:
            if start is None:
                start = y
            blank = 0
        elif start is not None:
            blank += 1
            if blank > gap:
                bands.append((start, y - blank))
                start = None
    if start is not None:
        bands.append((start, gray.height))

    regions: list[tuple[int, int, int, int]] = []
    for y0, y1 in bands:
        if y1 - y0 < min_height:
            continue
        strip = mask.crop((0, y0, gray.width, y1))
        columns = [value / 255 for value in
                   strip.resize((gray.width, 1), Image.BOX).tobytes()]
        filled = [x for x, density in enumerate(columns)
                  if density > column_fraction and vertical[x] < 0.9]
        if not filled:
            continue
        regions.append((max(0, filled[0] - pad), max(0, y0 - pad),
                        min(gray.width, filled[-1] + 1 + pad),
                        min(gray.height, y1 + pad)))
        if len(regions) >= max_regions:
            break
    return regions


def _otsu_cut(hist: list[int]) -> int:
    """Порог Оцу по гистограмме (0 — если кадр одноцветный)."""
    total = sum(hist)
    if not total:
        return 0
    sum_all = sum(i * h for i, h in enumerate(hist))
    best, best_var, weight_bg, sum_bg = 0, -1.0, 0, 0
    for level, count in enumerate(hist):
        weight_bg += count
        if not weight_bg:
            continue
        weight_fg = total - weight_bg
        if not weight_fg:
            break
        sum_bg += level * count
        mean_bg = sum_bg / weight_bg
        mean_fg = (sum_all - sum_bg) / weight_fg
        var = weight_bg * weight_fg * (mean_bg - mean_fg) ** 2
        if var > best_var:
            best_var, best = var, level
    return best + 1


def _ink_otsu_binarize(image, floor: int = 250):
    """Otsu по гистограмме БЕЗ фона страницы: порог ложится между
    цветом кнопки и цветом текста, а не между белым и кнопкой.

    Живой корень 2026-11-21: жёлтая кнопка #f5c211 (серый ~189) на
    белой странице (255) — Tesseract считает порог по всему кадру, и
    вся кнопка становится сплошным чёрным пятном, поглощая чёрный
    текст (проверено сохранённым бинаризованным кадром: доля чёрного
    внутри кнопки = 1.0). Белый текст на той же кнопке читался, потому
    что оставался светлым на чёрном. Исключение фона из гистограммы
    даёт порог ~116: кнопка белеет, текст остаётся чёрным.
    """
    gray = image.convert("L")
    hist = gray.histogram()
    cut = _otsu_cut(hist[:floor] + [0] * max(0, 256 - floor))
    if not cut:
        return image
    return gray.point(lambda v: 255 if v > cut else 0).convert("RGB")


def _strip_lines(binary, length: int, max_thickness: int):
    """Чёрно-белый кадр без прямых линий: рамок, подчёркиваний, таблиц.

    Линия — горизонтальная или вертикальная цепочка чернил длиннее
    length и тоньше max_thickness; сплошные блоки (залитая кнопка) не
    трогаются. На небольшом кропе рамки мешают Tesseract: обрезанные
    краем кадра, они сшиваются с текстом в один «символ», и текст,
    отлично видный глазу, не читается ни в одном масштабе (замер
    2026-11-23 на блоке якоря: «ИЕ» вместо «Item 3 Open»; без линий
    читаются оба слова). На полном кадре рамки замкнуты и вреда меньше.
    """
    import re

    width, height = binary.size
    data = bytearray(binary.convert("L").point(
        lambda v: 0 if v < 128 else 255).tobytes())
    runs = re.compile(b"\x00{%d,}" % max(1, length))

    def dark(y: int, x0: int, x1: int) -> bool:
        return data[y * width + x0:y * width + x1].count(0) >= 0.8 * (x1 - x0)

    for _ in range(2):
        for y in range(height):
            row = bytes(data[y * width:(y + 1) * width])
            for match in runs.finditer(row):
                x0, x1 = match.span()
                top, bottom = y, y
                while top > 0 and dark(top - 1, x0, x1):
                    top -= 1
                while bottom < height - 1 and dark(bottom + 1, x0, x1):
                    bottom += 1
                if bottom - top + 1 > max_thickness:
                    continue
                for line in range(top, bottom + 1):
                    data[line * width + x0:line * width + x1] = \
                        b"\xff" * (x1 - x0)
        if width > 1 and height > 1:
            data = bytearray(Image.frombytes(
                "L", (width, height), bytes(data))
                .transpose(Image.Transpose.TRANSPOSE).tobytes())
            width, height = height, width
    return Image.frombytes("L", (width, height), bytes(data)).convert("RGB")


def _locate_label(read_words, executable, raw_image, rect, label,
                  scales: tuple[float, ...] = LOCATE_SCALES,
                  cols: int = 6, rows: int = 4,
                  overlap: float = 0.15, budget_ms: float = 6000.0,
                  max_pixels: int = 40_000_000,
                  stats: dict | None = None,
                  on_pass=None, anchor: str | None = None) -> tuple:
    """Найти надпись: ink-Otsu -> мультимасштаб -> инверсия -> тайлы.

    Tesseract читает текст в узком диапазоне высот: при ~24 px уверенно,
    а на слишком крупном (40+ px) — молчит (живой кейс 2026-11-21:
    кнопка 36 px при upscale 2 давала текст ~100 px и не читалась ни в
    одном PSM). Поэтому масштаб подбирается перебором, а не константой.
    Тайлы — последний резерв для мелкого текста на большом пустом кадре.

    Порядок продуман по живым замерам: сначала дешёвый ink-Otsu на
    мелком масштабе (единственный проход, который берёт и кнопки
    средней яркости, и крупный текст 4K), затем обычный/инвертированный
    на базовом масштабе, который в живых прогонах срабатывает чаще
    всего, затем плотные блоки «чернил» и остальные масштабы.

    budget_ms ограничивает худший случай: без него промах стоил 36
    проходов и 19.1 с (замер 2026-11-21), что в десять раз больше
    бюджета действия 1.5-2 с. Масштабы крупнее max_pixels пропускаются:
    upscale 4.0 на кадре 4K — это 130 Мпикс и 4.4 с на один проход.

    on_pass(image, words, scale, pass_name, offset) зовётся на КАЖДОМ
    проходе: image — ровно то изображение, что ушло в OCR, words —
    распознанные слова В ЕГО координатах, offset — сдвиг кропа внутри
    масштабированного полного кадра ((0,0) для полнокадровых
    проходов; --vision-live/--vision-overlay рисуют поиск в реальном
    времени). Ошибки наблюдателя не должны ломать поиск, но callback
    из viewer безопасен по построению.

    Возвращает (point | None, pass_name, words).

    anchor — фраза-ориентир к label (см. _best_word). Проход, где якоря
    нет в кадре (кроп или тайл отрезал его), не может дать клик: берётся
    ближайшая к якорю надпись её блока, а не первая попавшаяся.

    Проход нашёл якорь, но не саму надпись — блок якоря один раз за поиск
    приближается до читабельной высоты текста и перечитывается
    (look_close): первый проход мелкий (0.35) и крупную кнопку карточки
    не разбирает, а ждать нормального кадра на всех масштабах —
    34 прохода и ~6 с (живой кейс 2026-11-23).
    """
    from PIL import ImageOps

    stats = stats if stats is not None else {}
    stats.update(passes=0, elapsed_ms=0.0, budget_hit=False)
    started = time.monotonic()
    seen: list[dict] = []  # лучший образец слов для диагностики промаха

    def expired() -> bool:
        elapsed = (time.monotonic() - started) * 1000
        if elapsed > budget_ms:
            stats["budget_hit"] = True
            return True
        return False

    def scaled(source, scale: float):
        return source.resize(
            (max(1, int(source.width * scale)),
             max(1, int(source.height * scale))),
            Image.Resampling.LANCZOS)

    def remember(words: list[dict]) -> None:
        if len(words) > len(seen):
            seen[:] = words

    zoomed = False

    def look_close(found_words: list[dict], scale: float):
        """Приблизить блок якоря и перечитать его (ANCHOR_ZOOM_*).

        found_words — слова расходившегося прохода В ЕГО координатах
        (полный кадр, кроп или тайл, уже сдвинутый на своё место).
        Слова приближения приводятся к ним же: bbox / zoom даёт кадр.
        """
        nonlocal zoomed
        chain = _anchor_phrase(found_words, anchor) if anchor else None
        if not chain or zoomed:
            return None
        zoomed = True
        anchor_word = chain[0]
        fx0, fy0, fx1, fy1 = _anchor_box(anchor_word)
        fx0 = max(0.0, fx0 / scale)
        fy0 = max(0.0, fy0 / scale)
        fx1 = min(raw_image.width, fx1 / scale)
        fy1 = min(raw_image.height, fy1 / scale)
        if fx1 - fx0 < 16 or fy1 - fy0 < 16:
            return None
        crop = raw_image.crop((int(fx0), int(fy0), math.ceil(fx1),
                               math.ceil(fy1)))
        _, top, _, bottom = _bbox_tuple(anchor_word["bbox"])
        base = ANCHOR_ZOOM_TEXT_PX * scale / max(1.0, bottom - top)
        # Якорь — из расходившегося прохода: в приближении фраза могла
        # не прочитаться, а без неё клика не будет. Координаты прохода
        # делятся на его масштаб и умножаются на zoom.
        anchor_boxes = [
            tuple(value / scale for value in _bbox_tuple(word["bbox"]))
            for word in chain]
        cap = math.sqrt(max_pixels / 4 / max(1, crop.width * crop.height))
        tried: set[tuple[float, str]] = set()
        for factor, suffix in ANCHOR_ZOOM_PASSES:
            if expired():
                return None
            zoom = min(cap, max(0.1, base * factor))
            if (round(zoom, 2), suffix) in tried:
                continue
            tried.add((round(zoom, 2), suffix))
            image = scaled(crop, zoom)
            source = image
            if suffix:
                source = _ink_otsu_binarize(image)
                if suffix == "-lines":
                    source = _strip_lines(source, ANCHOR_ZOOM_LINE_PX,
                                          ANCHOR_ZOOM_LINE_THICKNESS)
            pass_name = f"anchor-zoom{suffix}@{zoom:.2f}"
            dx, dy = round(fx0 * zoom), round(fy0 * zoom)
            stats["passes"] += 1
            crop_words = read_words(executable, source)
            if on_pass is not None:
                on_pass(source, crop_words, zoom, pass_name, (dx, dy))
            words = [
                {"text": word["text"],
                 "bbox": _shift_bbox(word["bbox"], dx, dy)}
                for word in crop_words]
            # Якорь — из расходившегося прохода (см. anchor_boxes).
            words.extend(
                {"text": word["text"],
                 "bbox": tuple(value * zoom for value in box)}
                for word, box in zip(chain, anchor_boxes))
            point = _word_click_point(words, label, rect, zoom, anchor)
            stats["elapsed_ms"] = (time.monotonic() - started) * 1000
            if point is not None:
                return point, pass_name, words
        return None

    def attempt(image, scale: float, pass_name: str):
        stats["passes"] += 1
        words = read_words(executable, image)
        remember(words)
        if on_pass is not None:
            on_pass(image, words, scale, pass_name, (0, 0))
        point = _word_click_point(words, label, rect, scale, anchor)
        stats["elapsed_ms"] = (time.monotonic() - started) * 1000
        return (point, pass_name, words) if point is not None else \
            look_close(words, scale)

    def attempt_regions(image, scale: float, pass_name: str):
        """Плотные кропы блоков содержимого вместо одного большого кадра.

        Внутри кропа сначала сырой вариант: на плотном кропе Tesseract
        сам считает порог по кнопке и тексту. Ink-Otsu — только добор,
        когда сырой проход не увидел ни одного слова (иначе цена полос
        удваивалась, живой замер 2026-11-21).
        """
        for x0, y0, x1, y1 in _ink_regions(image):
            if expired():
                return None
            crop = image.crop((x0, y0, x1, y1))
            stats["passes"] += 1
            words = read_words(executable, crop)
            variants = [("", words)]
            if not words:
                stats["passes"] += 1
                variants.append(
                    ("-inkotsu", read_words(executable,
                                            _ink_otsu_binarize(crop))))
            for suffix, found_words in variants:
                shifted = [
                    {"text": word["text"],
                     "bbox": _shift_bbox(word["bbox"], x0, y0)}
                    for word in found_words
                ]
                remember(shifted)
                if on_pass is not None:
                    on_pass(crop, found_words, scale, pass_name + suffix,
                            (x0, y0))
                point = _word_click_point(shifted, label, rect, scale, anchor)
                stats["elapsed_ms"] = (time.monotonic() - started) * 1000
                if point is not None:
                    return point, pass_name + suffix, shifted
                found = look_close(shifted, scale)
                if found is not None:
                    return found
            if expired():
                return None
        return None

    # 1) Дешёвый универсальный проход: локальный порог по «чернилам» на
    #    самом мелком масштабе. На 4K текст кнопки ~72 px и читается
    #    только после уменьшения (живой кейс: 1 проход, 109 мс).
    coarse = min(scales) if scales else 1.0
    scaled_cache = {coarse: scaled(raw_image, coarse)}
    base = scaled_cache[coarse]
    if base.width * base.height <= max_pixels:
        found = attempt(_ink_otsu_binarize(base), coarse, f"inkotsu@{coarse}")
        if found:
            return found

    # 2) Дальше по масштабам: полный кадр (нормальный/инвертированный),
    #    плотные блоки «чернил» и ink-Otsu. Полосы нужны на КАЖДОМ
    #    масштабе: мелкий изолированный текст теряется на большом кадре,
    #    а размер текста зависит от размера окна, а не от страницы.
    for scale in scales:
        if expired():
            break
        image = scaled_cache.get(scale)
        if image is None:
            image = scaled(raw_image, scale)
            scaled_cache[scale] = image
        if image.width * image.height > max_pixels:
            continue
        found = attempt(image, scale, f"normal@{scale}")
        if found:
            return found
        if expired():
            break
        found = attempt(ImageOps.invert(image.convert("RGB")), scale,
                        f"inverted@{scale}")
        if found:
            return found
        if expired():
            break
        if scale != coarse:
            found = attempt(_ink_otsu_binarize(image), scale,
                            f"inkotsu@{scale}")
            if found:
                return found
            if expired():
                break
        found = attempt_regions(image, scale, f"regions@{scale}")
        if found:
            return found

    if expired():
        return None, "none", seen

    base_scale = scales[0] if scales else 2.0
    image = scaled(raw_image, base_scale)
    inverted = ImageOps.invert(image.convert("RGB"))
    width, height = image.size
    for polarity, source in (("tiles", image),
                             ("tiles-inverted", inverted),
                             ("tiles-inkotsu", _ink_otsu_binarize(image))):
        for row in range(rows):
            for col in range(cols):
                if expired():
                    return None, "none", seen
                x0 = int(max(0, width / cols * col
                             - width * overlap / cols))
                y0 = int(max(0, height / rows * row
                             - height * overlap / rows))
                x1 = int(min(width, width / cols * (col + 1)
                             + width * overlap / cols))
                y1 = int(min(height, height / rows * (row + 1)
                             + height * overlap / rows))
                tile = source.crop((x0, y0, x1, y1))
                if not _tile_has_ink(tile):
                    continue
                ink = _ink_crop(
                    tile, inverted=polarity == "tiles-inverted")
                if ink is None:
                    continue
                crop, dx, dy = ink
                stats["passes"] += 1
                tile_words = read_words(executable, crop)
                if on_pass is not None:
                    on_pass(crop, tile_words, base_scale, polarity,
                            (x0 + dx, y0 + dy))
                shifted = [
                    {"text": word["text"],
                     "bbox": _shift_bbox(word["bbox"], x0 + dx, y0 + dy)}
                    for word in tile_words
                ]
                point = _word_click_point(shifted, label, rect, base_scale,
                                          anchor)
                stats["elapsed_ms"] = (time.monotonic() - started) * 1000
                remember(shifted)
                if point is not None:
                    return point, polarity, shifted
                found = look_close(shifted, base_scale)
                if found is not None:
                    return found
    return None, "none", seen



async def h_click_text(hc: HandlerContext, step: Step) -> None:
    """Live-only: найти текст в окне приложения (OCR) и кликнуть по нему.

    Chromium-окна почти не отдают содержимое через UIA, поэтому цель
    ищется глазами: захват окна -> слова с боксами -> центр слова ->
    клик через песочницу (получатель — окно под точкой).

    Окно СНАЧАЛА поднимается: захват идёт с экрана, и перекрытое окно
    дало бы пиксели чужого приложения (живой кейс 2026-11-21: Edge под
    VS Code — OCR читал чат и нашёл ложную «кнопку»).
    """
    if not hc.live:
        return
    ctx = hc.ctx
    label = step.params["text"]
    # params.anchor — фраза-ориентир: клик по ближайшей к ней надписи
    # её блока, когда одинаковых надписей на странице несколько.
    anchor = step.params.get("anchor")
    window_cfg = step.params.get("window")
    if not window_cfg:
        raise ScenarioError(
            f"{step.id}: window params required (поиск по окну)")
    await _ensure_step_window(ctx, step, step.id)

    from neuro.body.locator import Rect
    from neuro.body.visual_locator import (
        _capture_window,
        _find_tesseract,
        _read_words,
    )

    hwnd = await asyncio.to_thread(
        calc._find_existing_window,
        tuple(window_cfg["title_words"]),
        tuple(window_cfg.get("processes", ())))
    if hwnd is None:
        raise ScenarioError(f"{step.id}: app window not found")
    import win32gui

    left, top, right, bottom = await asyncio.to_thread(
        win32gui.GetWindowRect, hwnd)
    rect = Rect(left, top, right, bottom)
    upscale = float(step.params.get("upscale", 2))
    # upscale из шага — первый масштаб, дальше обычная лестница: мелкий
    # текст читается крупнее, крупный — мельче (живой кейс 2026-11-21).
    scales = tuple(dict.fromkeys((upscale, *LOCATE_SCALES)))
    retries = max(1, int(step.params.get("capture_retries", 3)))

    words: list[dict] = []
    point = None
    match_pass = "none"
    stats: dict = {}
    budget_ms = float(step.params.get("locate_budget_ms", 6000))
    deadline = time.monotonic() + budget_ms / 1000

    # --vision-live / --vision-overlay: каждый проход OCR уходит в окно
    # «глаза Нейро» (или на оверлей поверх приложения).
    on_pass = None
    if getattr(hc, "vision_viewer", None) is not None:
        from neuro.body.viewer import VisionFrame

        viewer = hc.vision_viewer
        last_pass: dict = {}
        screen_rect = (rect.x0, rect.y0, rect.x1, rect.y1)

        def on_pass(image, found_words, scale, pass_name, offset=(0, 0)):
            last_pass.update(image=image, words=found_words,
                             pass_name=pass_name, scale=scale,
                             offset=offset)
            viewer.show(VisionFrame(
                image=image, words=found_words, pass_name=pass_name,
                scale=scale, offset=offset, screen_rect=screen_rect,
                header=f"{step.id}: search {label!r}"))

    for attempt in range(1, retries + 1):
        remaining = (deadline - time.monotonic()) * 1000
        if remaining <= 100:
            break
        image = await asyncio.to_thread(_capture_window, rect)
        point, match_pass, words = await asyncio.to_thread(
            _locate_label, _read_words, _find_tesseract(), image,
            rect, label, scales=scales, budget_ms=remaining, stats=stats,
            on_pass=on_pass, anchor=anchor)
        if point is not None:
            break
        if attempt < retries:
            # Кадр мог быть снят до отрисовки страницы (живой кейс
            # 2026-11-21: белая страница вместо содержимого).
            await asyncio.sleep(0.6)
    if point is None:
        stamp = time.strftime("%H%M%S")
        fail_dir = Path(step.params.get("debug_dir", _DEBUG_DISPLAY_DIR))
        fail_dir.mkdir(parents=True, exist_ok=True)
        image.save(fail_dir / f"click_fail_{stamp}.png")
        # Бинаризованный кадр рядом с сырым: без него причину промаха
        # (глобальный порог съел кнопку) приходится угадывать.
        _ink_otsu_binarize(image).save(
            fail_dir / f"click_fail_{stamp}_inkotsu.png")
        found_preview = _page_sample(words)
        where = f" near anchor {anchor!r}" if anchor else ""
        raise ScenarioError(
            f"{step.id}: text {label!r}{where} not found on screen "
            f"after {retries} captures in {stats.get('passes', 0)} OCR "
            f"passes / {round(stats.get('elapsed_ms', 0))} ms "
            f"(budget {round(budget_ms)} ms total); "
            f"crop saved to {fail_dir.name}/click_fail_{stamp}.png; "
            f"ocr sample: {found_preview[:200]!r}")
    cx, cy = point
    if on_pass is not None:
        # Финальный кадр: что она выбрала и куда пойдёт мышь
        # (cx, cy — уже экранные координаты из _word_click_point).
        chosen = _best_word(last_pass.get("words", []), label, anchor)
        point_in_image = None
        if chosen is not None:
            bx0, by0, bx1, by1 = _bbox_tuple(chosen["bbox"])
            point_in_image = (int((bx0 + bx1) / 2), int((by0 + by1) / 2))
        hc.vision_viewer.show(VisionFrame(
            image=last_pass.get("image"), words=last_pass.get("words", []),
            chosen_text=chosen["text"] if chosen else None,
            click_point_image=point_in_image,
            click_point_screen=(cx, cy),
            scale=last_pass.get("scale", 1.0),
            offset=last_pass.get("offset", (0, 0)),
            screen_rect=last_pass.get("screen_rect"),
            pass_name=last_pass.get("pass_name", ""),
            header=(f"{step.id}: chose "
                    f"{chosen['text'] if chosen else label!r}")))
    await ctx.step(
        Action(type=ActionType.MOUSE_CLICK, x=cx, y=cy),
        _expectation(step), step.id)
    await ctx.emit_event("TextClicked", text=label, x=cx, y=cy,
                         anchor=anchor, ocr_pass=match_pass,
                         ocr_passes=stats.get("passes", 0),
                         locate_ms=round(stats.get("elapsed_ms", 0.0)))


def _text_present(words: list[dict], expected: str) -> bool:
    """Ожидаемый текст виден среди OCR-слов (пробелы/регистр стёрты)."""
    import re

    def norm(value: str) -> str:
        return re.sub(r"\s+", "", value).casefold()

    expected_n = norm(expected)
    joined = norm(" ".join(word["text"] for word in words))
    return expected_n in joined


def _word_visible(words: list[dict], expected_word: str) -> bool:
    """Одно слово видно: точная подстрока в любом OCR-слове ИЛИ
    нечёткое совпадение (OCR мелкого шрифта читает «Привет,» как
    «Привех,» — живой кейс 2026-11-18; порог 0.72 по длине слова)."""
    import difflib
    import re

    def norm(value: str) -> str:
        return re.sub(r"\s+", "", value).casefold()

    expected_n = norm(expected_word)
    if not expected_n:
        return True
    for word in words:
        candidate = norm(word["text"])
        if expected_n in candidate:
            return True
        if len(candidate) and len(expected_n) >= 4:
            ratio = difflib.SequenceMatcher(
                None, expected_n, candidate).ratio()
            if ratio >= 0.72:
                return True
    return False


def _letters(value: str) -> str:
    import re

    return re.sub(r"[^a-zа-яё0-9]", "", value.casefold())


def _missing_words(words: list[dict], expected_words: list[str]) -> list[str]:
    """Слово засчитано: подстрока/нечётко в любом OCR-слове (§выше),
    ЛИБО его буквы идут подряд в общем потоке OCR-строки — красные
    подчёркивания рвут слова на куски («При»+«ве»+«т»), но буквы
    остаются в порядке."""
    missing = [w for w in expected_words if not _word_visible(words, w)]
    if not missing:
        return []
    joined = _letters(" ".join(word["text"] for word in words))
    still_missing = []
    for expected in missing:
        if _letters(expected) and _letters(expected) not in joined:
            still_missing.append(expected)
    return still_missing


def _remove_red_ink(image):
    """Убрать красно-доминантные пиксели -> белый. Кейс 2026-11-18:
    красные волнистые подчёркивания проверки орфографии в Блокноте
    режут текст при OCR («Привет, Neuro!» читалась обрывками
    «При»+«Ne»+«о!»). Чёрный текст и синие элементы не красные —
    остаются."""
    from PIL import ImageChops

    r, g, b = image.split()
    redness = ImageChops.lighter(
        ImageChops.subtract(r, g), ImageChops.subtract(r, b))
    mask = redness.point(lambda v: 255 if v > 40 else 0)
    white = Image.new("RGB", image.size, (255, 255, 255))
    return Image.composite(white, image, mask)


def _phrase_in_joined(words: list[dict], phrase: str) -> bool:
    """Фраза видна, даже если OCR склеил её с соседними словами:
    склеиваем все OCR-слова без пробелов и ищем фразу целиком."""
    import re

    def norm(value: str) -> str:
        return re.sub(r"\s+", "", value).casefold()

    joined = norm(" ".join(word["text"] for word in words))
    return norm(phrase) in joined


# Текст адресной строки в OCR: схема (https://, file:///), домен с точками
# (en.wikipedia.org/wiki/VTuber), хвост без съеденной OCR схемы
# (org/wiki/VTuber), путь Windows (D:/…).
_ADDRESS_BAR_TEXT = (
    r":\s*[\\/]"
    r"|^[a-z0-9-]+(\.[a-z0-9-]+)+(/|$)"
    r"|^(org|com|net|ru|io|edu|gov|dev|app|tv|html?|php)(/|$)")


def _page_words(words: list[dict]) -> list[dict]:
    """Слова ниже адресной строки — сама страница, без полосы вкладок.

    Выше адресной строки лежат заголовки вкладок человека (в т.ч. чужих).
    Без адресной строки в кадре возвращаются все слова (Блокнот, кропы).
    Вкладки вертикальной полосой слева не охватывает.
    """
    import re

    bars = [_bbox_tuple(word["bbox"])[1] for word in words
            if word.get("bbox")
            and re.search(_ADDRESS_BAR_TEXT, word["text"], re.IGNORECASE)]
    if not bars:
        return words
    top = min(bars)
    return [word for word in words
            if not word.get("bbox") or _bbox_tuple(word["bbox"])[3] > top]


def _page_sample(words: list[dict], limit: int = 25) -> str:
    """Образец слов для диагноза промаха — начиная с адресной строки, а не
    с верхней полосы окна браузера.

    Живой прогон 2026-11-24 (Википедия) унёс в консоль и Event Log 25
    слов чужих вкладок и ни одного слова страницы."""
    return (" ".join(word["text"] for word in _page_words(words)[:limit])
            or "(no words)")


async def _read_window_words(window_cfg: dict):
    """Слова, которые глаза читают в окне приложения прямо сейчас:
    физический захват окна, ×3, без красных чернил.

    Корень №7 (2026-11-18): body.snapshot() отдаёт JPEG 1280x720 (для
    пиксельного verify — норм, для OCR-чтения текста — мусор: кроп по
    физическим координатам окна на уменьшенном кадре попадал мимо).
    Правило: OCR-чтение — только физический захват окна.
    """
    from neuro.body.locator import Rect
    from neuro.body.visual_locator import (
        _capture_window,
        _find_tesseract,
        _read_words,
    )

    hwnd = await asyncio.to_thread(
        calc._find_existing_window,
        tuple(window_cfg["title_words"]),
        tuple(window_cfg.get("processes", ())))
    if hwnd is None:
        raise ScenarioError("app window not found")
    import win32gui

    left, top, right, bottom = await asyncio.to_thread(
        win32gui.GetWindowRect, hwnd)
    image = await asyncio.to_thread(
        _capture_window, Rect(left, top, right, bottom))
    executable = _find_tesseract()
    image = _remove_red_ink(image).resize(
        (image.width * 3, image.height * 3), Image.Resampling.LANCZOS)
    words = await asyncio.to_thread(_read_words, executable, image)
    return words, image, (left, top, right, bottom)


async def h_verify_text_visible(hc: HandlerContext, step: Step) -> None:
    """Live-only: OCR должен увидеть набранный текст. Урок 2026-11-18:
    OCR полного экрана без увеличения не видит мелкий текст редактора —
    кропим до окна приложения (параметры шага) и увеличиваем ×2,
    проверяем ПО СЛОВАМ (фраза-склейка слишком хрупка). Headless —
    гвардия молчит, как у остальных обработчиков."""
    if not hc.live:
        return
    expected = step.params["text"]
    expected_words = (step.params.get("expect_words")
                      or [w for w in expected.split() if w])
    window_cfg = step.params.get("window")
    if not window_cfg:
        raise ScenarioError(
            "verify_text: window params required (кроп по окну)")

    words, image, (left, top, right, bottom) = await _read_window_words(
        window_cfg)
    viewer = getattr(hc, "vision_viewer", None)
    if viewer is not None:
        # --vision-live / --vision-overlay: что она читает прямо
        # сейчас при проверке. Кадр = окно ×3, scale=3.
        from neuro.body.viewer import VisionFrame

        viewer.show(VisionFrame(
            image=image, words=words, pass_name="verify", scale=3.0,
            screen_rect=(left, top, right, bottom),
            header=f"{step.id} verify: {expected!r}"))
    missing = _missing_words(words, expected_words)
    if missing and _phrase_in_joined(words, expected):
        # Слова нашлись, но OCR склеил их с соседним мусором —
        # для presence-проверки это успех.
        missing = []
    if missing:
        stamp = time.strftime("%H%M%S")
        fail_dir = Path(step.params.get("debug_dir", _DEBUG_DISPLAY_DIR))
        fail_dir.mkdir(parents=True, exist_ok=True)
        image.save(fail_dir / f"verify_fail_{stamp}.png")
        found_preview = _page_sample(words)
        raise ScenarioError(
            f"verify_text: words not visible on screen: {missing}; "
            f"ocr sample: {found_preview[:200]!r}; "
            f"crop saved to {fail_dir.name}/verify_fail_{stamp}.png")
    await hc.ctx.emit_event(
        "TextVerified", text=expected, words=expected_words)


# scroll_to_text: сколько листаний, прежде чем признать, что фразы на
# странице нет. Бесконечная лента не должна держать её вечно.
SCROLL_MAX_PAGES = 12
SCROLL_MAX_PAGES_LIMIT = 40
SCROLL_SETTLE_S = 0.7


def _word_place(word: dict) -> tuple:
    """Слово с положением, округлённым до 4 px кадра, чтобы дрожание
    OCR не выдало два одинаковых экрана за разные."""
    return (_letters(word["text"]),
            tuple(round(value / 4) for value in _bbox_tuple(word["bbox"])))


def _screen_signature(words: list[dict]) -> set[tuple]:
    """Что видно на экране."""
    return {_word_place(word) for word in words
            if word.get("text") and word.get("bbox")}


def _same_screen(before: set, after: set) -> bool:
    """Два взгляда на один и тот же экран: совпадает не меньше 90% слов.
    Не строгое равенство: анимированный баннер меняет несколько слов,
    страница при этом стоит на месте. Листание сдвигает страницу почти
    на весь экран — у соседних экранов общая лишь десятая часть слов."""
    return len(before & after) >= 0.9 * len(before | after)


def _chrome_signatures(before: set, after: set) -> set:
    """Слова, оставшиеся на месте при листании, — полоса вкладок и
    адресная строка: страница уходит почти на весь экран, хром стоит.
    Адрес локальной страницы глаза читают мусором, по тексту его не
    узнать. На месте осталась половина слов и больше — экран не
    листался, хром из такой пары не вычислить."""
    common = before & after
    return common if len(common) * 2 <= len(after) else set()


def _scroll_report_lines(looks: list[list[dict]], chrome: set) -> list[str]:
    """Одна строка — один взгляд: что она прочитала на экране, без хрома
    браузера."""
    return [
        " ".join(word["text"] for word in page
                 if not word.get("bbox")
                 or _word_place(word) not in chrome) or "(no words)"
        for page in looks]


async def h_scroll_to_text(hc: HandlerContext, step: Step) -> None:
    """Live-only: листать страницу вниз (PageDown), пока фраза не
    появится на экране — нужное место где-то на длинной странице, где
    именно, план не знает.

    Один взгляд = одно чтение окна. Фраза ищется ниже адресной строки:
    заголовок вкладки повторяет заголовок страницы и не раз дал бы
    «нашла» ещё на первом экране. Стоп — фраза видна; экран два раза
    подряд один и тот же (страница кончилась); листаний больше
    max_pages. Не нашла — честный отказ словами страницы без хрома
    браузера; рядом со снимком — построчный файл взглядов: снимок
    показывает только последний экран, а фраза могла быть пропущена
    раньше.

    Листание живёт внутри одного шага: в цикле из recovery каждый
    промах был бы PlanStepFailed (+0.25 frustration), и терпение
    кончилось бы на третьем взгляде. P0 проверяется между атомарными
    действиями (§27.1). Headless — гвардия молчит.
    """
    if not hc.live:
        return
    ctx = hc.ctx
    text = step.params["text"]
    wanted = (step.params.get("expect_words")
              or [w for w in text.split() if w])
    window_cfg = step.params.get("window")
    if not window_cfg:
        raise ScenarioError(
            "scroll_to_text: window params required (листать можно "
            "только в окне приложения)")
    max_pages = min(SCROLL_MAX_PAGES_LIMIT, max(
        1, int(step.params.get("max_pages", SCROLL_MAX_PAGES))))
    settle = float(step.params.get("settle", SCROLL_SETTLE_S))

    await ctx.emit_step(step.id, "start")
    seen: set = set()
    chrome: set = set()
    looks: list[list[dict]] = []
    flips = 0
    while True:
        if hc.preemption_check():
            await ctx.emit_step(step.id, "preempted")
            raise ScenarioPreempted(
                f"{step.id}: preempted by P0 before page {flips + 1}")
        await _ensure_step_window(ctx, step, step.id)
        words, image, _ = await _read_window_words(window_cfg)
        page = _page_words(words)
        missing = _missing_words(page, wanted)
        if not missing or _phrase_in_joined(page, text):
            await ctx.emit_step(step.id, "done")
            return
        looks.append(page)
        signature = _screen_signature(page)
        if flips >= max_pages or (flips and _same_screen(seen, signature)):
            break
        chrome = _chrome_signatures(seen, signature) or chrome
        seen = signature
        # Чтение шло секунду-другую: окно поднимается вплотную перед
        # нажатием, иначе PageDown уйдёт в чужое окно.
        await _ensure_step_window(ctx, step, step.id)
        verdict = await ctx.body.execute(
            Action(type=ActionType.KEY_PRESS, key="pagedown"))
        if not verdict.allowed:
            raise ScenarioError(f"{step.id}: blocked — {verdict.reason}")
        flips += 1
        if settle > 0:
            await asyncio.sleep(settle)

    stamp = time.strftime("%H%M%S")
    fail_dir = Path(step.params.get("debug_dir", _DEBUG_DISPLAY_DIR))
    fail_dir.mkdir(parents=True, exist_ok=True)
    image.save(fail_dir / f"scroll_fail_{stamp}.png")
    lines = _scroll_report_lines(looks, chrome)
    (fail_dir / f"scroll_fail_{stamp}.txt").write_text(
        f"scroll_to_text: {text!r} not found after {flips} page downs\n"
        + "".join(f"look {number}, after {number - 1} page downs: "
                  f"{line}\n" for number, line in enumerate(lines, 1)),
        encoding="utf-8")
    raise ScenarioError(
        f"scroll_to_text: {missing} not found after {flips} page downs; "
        f"page shows: {' '.join(lines[-1].split()[:25])[:200]!r}; "
        f"crop saved to {fail_dir.name}/scroll_fail_{stamp}.png")


async def h_ensure_mode(hc: HandlerContext, step: Step) -> None:
    """Инженерный режим. Индикатор «уже там» — trigButton (scoped).
    Кейс 2026-11-18 (calculator_expression): свежий экземпляр ещё
    отрисовывался — trigButton не успел появиться, сценарий ушёл в
    Alt+2 фоллбок и набирал выражение в разваливающийся UI (2+2*2
    доехало как «2»). Поэтому: подождать trigButton ДО вывода «мы не
    в Scientific» и ПОДТВЕРДИТЬ режим после переключения (live)."""
    ctx = hc.ctx
    change = Expectation(region=None)
    if hc.live:
        # Холодный старт через Search грузится 5-10 c (кейс 2026-11-19:
        # 4.5 c не хватило свежему экземпляру отрисоваться).
        for _ in range(20):
            if await _locate_fg(ctx, calc.TRIG_MENU) is not None:
                return
            await asyncio.sleep(0.5)
    if await _locate_fg(ctx, calc.TRIG_MENU) is not None:
        return
    switched = False
    if await _locate_fg(ctx, calc.SCIENTIFIC) is not None:
        await _click_fg(ctx, calc.SCIENTIFIC, change, "switch_scientific")
        await asyncio.sleep(0.5)
        switched = True
    if not switched:
        pane = await _pane_open(ctx)
        if (pane is not True
                and await _locate_fg(ctx, calc.TOGGLE_NAV) is not None):
            if hc.live:
                await _trace(ctx, "before_nav_click")
            await _click_fg(ctx, calc.TOGGLE_NAV, change, "open_nav")
            if hc.live:
                await _trace(ctx, "after_nav_click")
            await asyncio.sleep(0.6)
            if hc.live and await _pane_open(ctx) is False:
                if await calc._ensure_calculator_focus(ctx):
                    if await _locate_fg(ctx, calc.TOGGLE_NAV) is not None:
                        await _click_fg(ctx, calc.TOGGLE_NAV, change,
                                        "reopen_nav")
                        await asyncio.sleep(0.6)
        if await _locate_fg(ctx, calc.SCIENTIFIC) is not None:
            await _click_fg(ctx, calc.SCIENTIFIC, change, "switch_scientific")
            await asyncio.sleep(0.5)
            switched = True
    if not switched and hc.live and await calc._ensure_calculator_focus(ctx):
        if await _locate_fg(ctx, calc.SCIENTIFIC) is not None:
            await _click_fg(ctx, calc.SCIENTIFIC, change, "switch_scientific")
            await asyncio.sleep(0.5)
            switched = True
    if not switched:
        if hc.live and not await calc._ensure_calculator_focus(ctx):
            raise ScenarioError(
                "switch_scientific: cannot focus calculator window")
        disp = await _locate_fg(ctx, calc.DISPLAY)
        if disp is not None:
            cx, cy = disp.center
            await ctx.body.execute(
                Action(type=ActionType.MOUSE_CLICK, x=cx, y=cy))
            await asyncio.sleep(0.2)
        await ctx.step(Action(type=ActionType.KEY_PRESS, key="alt+2"),
                       change, "switch_scientific_fallback")
    if hc.live:
        # Переключение требует подтверждения: Alt+2/навигация могли не
        # сработать — тихий неверный режим недопустим.
        for _ in range(20):
            if await _locate_fg(ctx, calc.TRIG_MENU) is not None:
                return
            await asyncio.sleep(0.5)
        raise ScenarioError(
            "ensure_mode: mode did not become Scientific (trigButton "
            "not detected after switch)")


async def h_stabilize_display(hc: HandlerContext, step: Step) -> None:
    """Стабилизация геометрии дисплея — режим уже Scientific. Чтение
    проверочное: OCR стартового «0» может давать пустые кадры; сдаёмся
    только после серии неудач, сохранив причину."""
    ctx = hc.ctx
    prev_rect = None
    stable = False
    read_error: Exception | None = None
    consecutive_failures = 0
    for _ in range(30):
        await asyncio.sleep(0.15)
        try:
            text = await _read_fg(ctx, calc.DISPLAY)
        except RuntimeError as exc:
            read_error = exc
            consecutive_failures += 1
            if consecutive_failures >= 8:
                break
            continue
        consecutive_failures = 0
        if not text:
            continue
        rect = await _locate_fg(ctx, calc.DISPLAY)
        if rect is None:
            continue
        if prev_rect is not None and rect == prev_rect:
            stable = True
            break
        prev_rect = rect
    if not stable:
        raise ScenarioError(
            "launch_calculator: display not stable/readable "
            "in foreground window"
            + (f"; last read error: {read_error}" if read_error else "")
        )


async def h_ensure_angle_unit(hc: HandlerContext, step: Step) -> None:
    """Единица угла: активная вкладка единственная (degButton ⇔ DEG,
    radButton ⇔ RAD). RAD/GRAD ломают финальную математику → клик по
    видимой вкладке циклит DEG→RAD→GRAD→DEG (проверяется
    перечитыванием). Судья — по-прежнему финальная математика."""
    if not hc.live:
        return
    ctx = hc.ctx
    unit_state, unit_rect = await calc._angle_unit_state(ctx)
    await ctx.emit_event("AngleUnitTrace", name=unit_state or "not found")
    if unit_state is None or unit_state == "DEG":
        return
    fixed = False
    for attempt in (1, 2, 3):
        await ctx.emit_step("reset_angle_unit", "start")
        cx, cy = unit_rect.center
        verdict = await ctx.body.execute(
            Action(type=ActionType.MOUSE_CLICK, x=cx, y=cy))
        if not verdict.allowed:
            raise ScenarioError(
                f"reset_angle_unit: blocked — {verdict.reason}")
        await asyncio.sleep(0.3)
        unit_state, unit_rect = await calc._angle_unit_state(ctx)
        await ctx.emit_event(
            "AngleUnitTrace",
            name=unit_state or "not found",
            attempt=attempt,
        )
        await ctx.emit_step("reset_angle_unit", "done")
        if unit_state == "DEG":
            fixed = True
            break
        if unit_rect is None:
            break
    if not fixed:
        raise ScenarioError(
            f"angle unit did not reach DEG in 3 clicks "
            f"(last: {unit_state or 'not found'})")


async def h_clear_display(hc: HandlerContext, step: Step) -> None:
    """Калькулятор помнит выражение между запусками (остаток давал
    cos(1°)); при нечитаемом дисплее Esc безопаснее молчания."""
    await calc._clear_display(hc.ctx, Expectation(region=None))


async def h_type_char(hc: HandlerContext, step: Step) -> None:
    await hc.ctx.step(
        Action(type=ActionType.KEY_TYPE, char=step.params["char"]),
        _expectation(step),
        step.id,
    )


async def h_press_target(hc: HandlerContext, step: Step) -> None:
    target = Target(
        automation_id=step.params["target_aid"],
        names=tuple(step.params.get("names", ())),
    )
    await _click_fg(hc.ctx, target, _expectation(step), step.id)


async def h_open_trig_and_cos(hc: HandlerContext, step: Step) -> None:
    """cos ПОСТФИКСНЫЙ: клик мгновенно применяет функцию к дисплею.
    Флайаут анимируется → координаты только после стабилизации.
    Гвардии 2nd/hyp — ВНУТРИ флайаута; судья — финальная математика."""
    ctx = hc.ctx
    change = Expectation(region=None)
    if not hc.live:
        cos_rect = await _locate_fg(ctx, calc.COS)
        if cos_rect is None:
            await _click_fg(ctx, calc.TRIG_MENU, change, "open_trig_menu")
            for _ in range(10):
                await asyncio.sleep(0.01)
                cos_rect = await _locate_fg(ctx, calc.COS)
                if cos_rect is not None:
                    break
        if cos_rect is None:
            raise ScenarioError(
                "press_cos: cos not found after flyout open")
        cx, cy = cos_rect.center
        await ctx.step(Action(type=ActionType.MOUSE_CLICK, x=cx, y=cy),
                       change, "press_cos")
        return

    last_dbg = ""
    for attempt in (1, 2, 3):
        await calc._ensure_calculator_focus(ctx)
        cos_rect = await _locate_fg(ctx, calc.COS)
        if cos_rect is None:
            trig_rect = await _locate_fg(ctx, calc.TRIG_MENU)
            if trig_rect is None:
                last_dbg = "trigButton not found"
                continue
            await _trace(ctx, f"before_trig_click_{attempt}")
            cx, cy = trig_rect.center
            await ctx.step(
                Action(type=ActionType.MOUSE_CLICK, x=cx, y=cy),
                change, "open_trig_menu" if attempt == 1
                else "reopen_trig_menu")
            await _trace(ctx, f"after_trig_click_{attempt}")
            prev = None
            cos_rect = None
            for _ in range(20):
                await asyncio.sleep(0.15)
                cur = await _locate_fg(ctx, calc.COS)
                if cur is not None and prev == cur:
                    cos_rect = cur
                    break
                prev = cur
            if cos_rect is None:
                last_dbg = "cos not stable after flyout open"
                continue
        # Гвардии липких режимов флайаута: 2nd/hyp переживают
        # перезапуск (диагностировано: cos⁻¹ вместо cos).
        for guard_target, guard_step in ((calc.TRIG_2ND, "reset_2nd"),
                                         (calc.TRIG_HYP, "reset_hyp")):
            if await _toggle_fg(ctx, guard_target) is True:
                await _click_fg(ctx, guard_target, change, guard_step)
                await asyncio.sleep(0.3)
        # После возможных сбросов — свежая стабилизация координат.
        prev = None
        cos_rect = None
        for _ in range(20):
            await asyncio.sleep(0.15)
            cur = await _locate_fg(ctx, calc.COS)
            if cur is not None and prev == cur:
                cos_rect = cur
                break
            prev = cur
        if cos_rect is None:
            last_dbg = "cos not stable after guards"
            continue
        cx, cy = cos_rect.center
        await ctx.step(Action(type=ActionType.MOUSE_CLICK, x=cx, y=cy),
                       change, "press_cos")
        return
    dbg = ""
    debug = getattr(ctx.find, "debug_state", None)
    if debug is not None:
        dbg = await asyncio.to_thread(debug)
    raise ScenarioError(
        f"press_cos: cos not applied in 3 attempts ({last_dbg}; {dbg})")


async def h_read_display(hc: HandlerContext, step: Step) -> float:
    """Чтение результата из активного окна (режим глаз решает источник)."""
    ctx = hc.ctx
    if hc.live and hc.eyes == "ocr":
        display_rect = await _locate_fg(ctx, calc.DISPLAY)
        if display_rect is None:
            raise ScenarioError(
                "read_display: CalculatorResults not found in foreground")
        try:
            reader = hc.display_reader or TesseractDisplayReader()
            text = await asyncio.to_thread(reader.read, display_rect)
        except DisplayOcrError as exc:
            raise ScenarioError(
                f"read_display: Tesseract OCR failed: {exc}") from exc
        await ctx.emit_event(
            "DisplayOcrRead",
            source="tesseract",
            text=text,
            bbox=[display_rect.x0, display_rect.y0,
                  display_rect.x1, display_rect.y1],
        )
    else:
        try:
            text = await _read_fg(ctx, calc.DISPLAY)
        except RuntimeError as exc:
            raise ScenarioError(
                f"read_display: could not read result: {exc}") from exc
        if hc.live and hc.eyes == "vision":
            display_rect = await _locate_fg(ctx, calc.DISPLAY)
            if display_rect is None:
                raise ScenarioError(
                    "read_display: CalculatorResults not found visually")
            await ctx.emit_event(
                "DisplayOcrRead",
                source="visual-target-finder",
                text=text,
                bbox=[display_rect.x0, display_rect.y0,
                      display_rect.x1, display_rect.y1],
            )
    return calc._parse_display(text)


HANDLERS: dict[str, Any] = {
    "launch_or_focus": h_launch_or_focus,
    "ensure_mode": h_ensure_mode,
    "stabilize_display": h_stabilize_display,
    "ensure_angle_unit": h_ensure_angle_unit,
    "clear_display": h_clear_display,
    "type_char": h_type_char,
    "type_text": h_type_text,
    "press_key": h_press_key,
    "wait": h_wait,
    "focus_window": h_focus_window,
    "click_text": h_click_text,
    "press_target": h_press_target,
    "open_trig_and_cos": h_open_trig_and_cos,
    "read_display": h_read_display,
    "verify_text_visible": h_verify_text_visible,
    "scroll_to_text": h_scroll_to_text,
}


def calculator_plan(angle: int = 40) -> Plan:
    """Эталонный сценарий Phase 1/2 как декларативный план Phase 3.
    Угол параметризован: judge = cos(angle), цифры генерируются из
    него (запрос создателя 2026-11-19: «найди косинус 45»)."""
    # 0.0003: цифра на оконной геометрии занимает ~0.03% экрана
    # (корень №13, живой прогон 5199), 0.0005 откалиброван на
    # развёрнутом окне. FLOOR = 0.0002 — запас сохранён.
    tiny = {"min_changed": 0.0003, "timeout_s": 1.5}
    digits = [
        Step(id=f"digit_{d}", kind="type_char", params={"char": d},
             expectation=tiny)
        for d in str(angle)
    ]
    return Plan(
        name="calculator",
        goal=f"compute cos({angle}°) through the UI, verify against math.cos",
        judge={
            "kind": "close_to",
            "value": math.cos(math.radians(angle)),
            "tolerance": calc.TOLERANCE,
        },
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True),
            Step(id="ensure_mode", kind="ensure_mode", safe_interrupt=True),
            Step(id="stabilize", kind="stabilize_display",
                 safe_interrupt=True),
            Step(id="angle_unit", kind="ensure_angle_unit",
                 safe_interrupt=True),
            Step(id="clear", kind="clear_display", safe_interrupt=True),
            *digits,
            Step(id="press_cos", kind="open_trig_and_cos",
                 safe_interrupt=True),
            Step(id="press_equals", kind="press_target",
                 params={"target_aid": "equalButton",
                         "names": ["=", "Equals", "Равно"]}),
            Step(id="read_result", kind="read_display"),
        ],
    )


def calculator_expression_plan() -> Plan:
    """Та же программа (калькулятор), другая цель: 2+2*2 = 6 —
    проверяем, что судья и план параметризуются целью."""
    return Plan(
        name="calculator_expression",
        goal="compute 2+2*2 through the UI (order of operations), judge = 6",
        judge={"kind": "close_to", "value": 6.0, "tolerance": 1e-9},
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True),
            Step(id="ensure_mode", kind="ensure_mode", safe_interrupt=True),
            Step(id="stabilize", kind="stabilize_display",
                 safe_interrupt=True),
            Step(id="clear", kind="clear_display", safe_interrupt=True),
            Step(id="expression", kind="type_text",
                 params={"text": "2+2*2="},
                 expectation={"min_changed": 0.001, "timeout_s": 2.0},
                 confidence=0.95),
            Step(id="read_result", kind="read_display"),
        ],
    )


def notepad_note_plan() -> Plan:
    """Заменить текст в Блокноте: выделить всё -> удалить -> написать
    заново -> проверить. Первое РЕАЛЬНОЕ использование recovery-цепочек:
    если проверка не прошла — повторить набор и проверить снова."""
    note = "Задача выполнена!"
    tiny = {"min_changed": 0.0005, "timeout_s": 2.0}
    clear_steps = [
        Step(id="clear_select_all", kind="press_key",
             params={"key": "ctrl+a"}, safe_interrupt=True),
        Step(id="clear_delete", kind="press_key",
             params={"key": "delete"}, safe_interrupt=True),
    ]
    typing = [
        Step(id=f"type_{index}", kind="type_text", params={"text": chunk},
             expectation=tiny, confidence=0.9)
        for index, chunk in enumerate(("Задача", "выполнена!"))
    ]
    return Plan(
        name="notepad_note",
        goal="replace Notepad content with the task note, verify it",
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={
                     "window": {"title_words": ["блокнот", "notepad"],
                                "processes": ["notepad.exe"]},
                     "search_query": "блокнот",
                     "settle_seconds": 1.2,
                 }),
            *clear_steps,
            *typing,
            Step(id="verify_text", kind="verify_text_visible",
                 params={"text": note,
                         "expect_words": ["Задача", "выполнена!"],
                         "window": {"title_words": ["блокнот", "notepad"],
                                    "processes": ["notepad.exe"]}},
                 safe_interrupt=True,
                 max_retries=2,
                 recovery=[s.id for s in clear_steps
                           + typing]),
        ],
    )


def notepad_plan() -> Plan:
    """Вторая задача планера (§30 итерация 2): открыть Блокнот и набрать
    приветствие. Доказывает общность: то же ядро шагов, другие параметры
    окна и поиска — никакого нового кода исполнения."""
    text_chunks = ("Привет,", "Neuro!")
    tiny = {"min_changed": 0.0005, "timeout_s": 2.0}
    typing_steps = [
        Step(id=f"type_{index}", kind="type_text", params={"text": chunk},
             expectation=tiny, confidence=0.9)
        for index, chunk in enumerate(text_chunks)
    ]
    return Plan(
        name="notepad",
        goal="open Notepad and type a greeting, verify it is visible",
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={
                     "window": {"title_words": ["блокнот", "notepad"],
                                "processes": ["notepad.exe"]},
                     "search_query": "блокнот",
                 }),
            *typing_steps,
            Step(id="verify_text", kind="verify_text_visible",
                 params={"text": "Привет, Neuro!",
                         "expect_words": ["Привет,", "Neuro!"],
                         "window": {"title_words": ["блокнот", "notepad"],
                                    "processes": ["notepad.exe"]}},
                 safe_interrupt=True),
        ],
    )


def _own_tab(window: dict, tag: str = "") -> Step:
    """Открыть свою вкладку (ctrl+t). Живой кейс 2026-11-23: план печатал
    тестовую ссылку поверх страницы, открытой человеком; с этого шага
    работа идёт в своей вкладке. Нажатие проверено по экрану (новая
    вкладка его меняет): потерянный ctrl+t — провал шага, а не ссылка в
    чужой вкладке двумя шагами позже. recovery — как у focus_address_bar:
    окно потерялось — поднять и повторить."""
    return Step(id=f"new_tab{tag}", kind="press_key", safe_interrupt=True,
                params={"key": "ctrl+t", "window": window},
                recovery=["refocus"])


def _close_own_tab(window: dict, result_text: str,
                   tag: str = "") -> list[Step]:
    """Результат показан секунду, затем своя вкладка закрывается — только
    если на экране всё ещё виден её результат (only_if_text): чужая
    вкладка выглядит иначе, и при любой путанице она остаётся открытой.
    Проваленный план до сюда не доходит — его вкладка остаётся как
    свидетель."""
    return [
        Step(id=f"show_result{tag}", kind="wait", safe_interrupt=True,
             params={"seconds": 1.0}),
        Step(id=f"close_tab{tag}", kind="press_key", safe_interrupt=True,
             params={"key": "ctrl+w", "verify": False, "window": window,
                     "only_if_text": result_text}),
    ]


def browser_plan(url: str, expected_text: str,
                 expect_words: tuple[str, ...] | None = None) -> Plan:
    """Третья задача планера: навигация в браузере (§30, проверка
    общности — калькулятор больше не в центре).

    Ни одного нового вида действия: launch_or_focus + press_key +
    type_text + wait + verify_text_visible. Открытие адресной строки —
    ctrl+l, ввод URL по символам проверяет спецсимволы (`:`, `/`, `.`),
    wait — ожидание рендера страницы, verify — OCR видимого текста.

    Живой прогон требует, чтобы браузер (msedge.exe/chrome.exe) был
    разрешён в config/sandbox_policy.yaml: песочница fail-closed, и
    расширение allowlist — осознанное решение создателя, не плана.
    """
    words = list(expect_words) if expect_words else [
        w for w in expected_text.split() if w]
    window = {"title_words": ["microsoft edge", "edge", "google chrome",
                              "chrome"],
              "processes": ["msedge.exe", "chrome.exe"]}
    tiny = {"min_changed": 0.0002, "timeout_s": 1.5}

    # Recovery-гвардии (recovery_only: в основном проходе не идут):
    # вернуть окно, встать в адресную строку, выделить старое содержимое
    # — только после этого повтор шага безопасен.
    refocus = Step(id="refocus", kind="focus_window", recovery_only=True,
                   params={"window": window})
    clear_bar = Step(id="clear_bar", kind="press_key", recovery_only=True,
                     params={"key": "ctrl+a", "verify": False})
    focus_bar = Step(id="focus_address_bar", kind="press_key",
                     params={"key": "ctrl+l", "verify": False},
                     safe_interrupt=True,
                     recovery=["refocus"])

    return Plan(
        name="browser",
        goal=f"open the browser, navigate to {url}, verify the page text",
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={
                     "window": window,
                     "search_query": "edge",
                     # Браузер стартует заметно дольше Блокнота.
                     "settle_seconds": 3.0,
                 }),
            _own_tab(window),
            focus_bar,
            Step(id="type_url", kind="type_text",
                 params={"text": url, "window": window, "pace": URL_TYPE_PACE},
                 expectation=tiny, safe_interrupt=True, confidence=0.9,
                 recovery=["refocus", "focus_address_bar", "clear_bar"]),
            Step(id="press_enter", kind="press_key",
                 params={"key": "enter"}, safe_interrupt=True),
            Step(id="wait_render", kind="wait",
                 params={"seconds": 3.0}, safe_interrupt=True),
            Step(id="verify_text", kind="verify_text_visible",
                 params={"text": expected_text, "expect_words": words,
                         "window": window},
                 safe_interrupt=True,
                 max_retries=2,
                 recovery=["refocus", "focus_address_bar", "clear_bar",
                           "type_url", "press_enter", "wait_render"]),
            *_close_own_tab(window, expected_text),
            refocus,
            clear_bar,
        ],
    )


def browser_moving_plan(url: str, expected_text: str, button_text: str,
                        rounds: int = 5, upscale: float = 2.0,
                        expect_words: tuple[str, ...] | None = None,
                        locate_budget_ms: float = 6000.0) -> Plan:
    """Пятая задача планера: цель ПЕРЕМЕЩАЕТСЯ после каждого клика.

    Проверяет не «нашёл элемент», а поиск по всей странице: каждая
    итерация — новый захват окна и новый OCR, потому что кнопка уже в
    другой точке. После `rounds` кликов появляется результат.

    locate_budget_ms ограничивает худший случай поиска: мелкая кнопка
    требует больше проходов (масштаб + тайлы), и потолок задаётся
    вызывающим, а не зашит в лестницу масштабов.

    Интернет не нужен: страница локальная и детерминированная.
    """
    words = list(expect_words) if expect_words else [
        w for w in expected_text.split() if w]
    window = {"title_words": ["microsoft edge", "edge", "google chrome",
                              "chrome"],
              "processes": ["msedge.exe", "chrome.exe"]}
    tiny = {"min_changed": 0.0002, "timeout_s": 1.5}

    refocus = Step(id="refocus", kind="focus_window", recovery_only=True,
                   params={"window": window})
    clear_bar = Step(id="clear_bar", kind="press_key", recovery_only=True,
                     params={"key": "ctrl+a", "verify": False})
    settle = Step(id="settle", kind="wait", recovery_only=True,
                  params={"seconds": 0.6})

    click_steps = [
        Step(id=f"click_{index}", kind="click_text",
             params={"text": button_text, "window": window,
                     "upscale": upscale,
                     "locate_budget_ms": locate_budget_ms},
             expectation={"min_changed": 0.0002, "timeout_s": 2.5},
             safe_interrupt=True,
             max_retries=2,
             recovery=["refocus", "settle"])
        for index in range(1, rounds + 1)
    ]

    return Plan(
        name="browser_moving",
        goal=(f"open the browser, navigate to {url}, click the moving "
              f"{button_text!r} {rounds} times, verify the result"),
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={"window": window, "search_query": "edge",
                         "settle_seconds": 3.0}),
            _own_tab(window),
            Step(id="focus_address_bar", kind="press_key",
                 params={"key": "ctrl+l", "verify": False},
                 safe_interrupt=True, recovery=["refocus"]),
            Step(id="type_url", kind="type_text",
                 params={"text": url, "window": window, "pace": URL_TYPE_PACE},
                 expectation=tiny, safe_interrupt=True, confidence=0.9,
                 recovery=["refocus", "focus_address_bar", "clear_bar"]),
            Step(id="press_enter", kind="press_key",
                 params={"key": "enter"}, safe_interrupt=True),
            Step(id="wait_render", kind="wait",
                 params={"seconds": 3.0}, safe_interrupt=True),
            *click_steps,
            Step(id="wait_result", kind="wait",
                 params={"seconds": 1.5}, safe_interrupt=True),
            Step(id="verify_result", kind="verify_text_visible",
                 params={"text": expected_text, "expect_words": words,
                         "window": window},
                 safe_interrupt=True,
                 max_retries=2,
                 recovery=["refocus", "settle"]),
            *_close_own_tab(window, expected_text),
            refocus,
            clear_bar,
            settle,
        ],
    )


def browser_action_plan(url: str, expected_text: str, button_text: str,
                        expect_words: tuple[str, ...] | None = None) -> Plan:
    """Четвёртая задача планера: действие ВНУТРИ страницы.

    Навигация та же, но дальше цель ищется глазами: `click_text`
    находит надпись кнопки через OCR и кликает по её центру (UIA в
    Chromium содержимое страницы почти не отдаёт). Результат появляется
    ТОЛЬКО после клика — значит успешная OCR-проверка доказывает, что
    клик действительно произошёл.

    Интернет не нужен и не используется: страница локальная.
    """
    words = list(expect_words) if expect_words else [
        w for w in expected_text.split() if w]
    window = {"title_words": ["microsoft edge", "edge", "google chrome",
                              "chrome"],
              "processes": ["msedge.exe", "chrome.exe"]}
    tiny = {"min_changed": 0.0002, "timeout_s": 1.5}

    refocus = Step(id="refocus", kind="focus_window", recovery_only=True,
                   params={"window": window})
    clear_bar = Step(id="clear_bar", kind="press_key", recovery_only=True,
                     params={"key": "ctrl+a", "verify": False})

    return Plan(
        name="browser_action",
        goal=(f"open the browser, navigate to {url}, click "
              f"{button_text!r}, verify the result text"),
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={"window": window, "search_query": "edge",
                         "settle_seconds": 3.0}),
            _own_tab(window),
            Step(id="focus_address_bar", kind="press_key",
                 params={"key": "ctrl+l", "verify": False},
                 safe_interrupt=True, recovery=["refocus"]),
            Step(id="type_url", kind="type_text",
                 params={"text": url, "window": window, "pace": URL_TYPE_PACE},
                 expectation=tiny, safe_interrupt=True, confidence=0.9,
                 recovery=["refocus", "focus_address_bar", "clear_bar"]),
            Step(id="press_enter", kind="press_key",
                 params={"key": "enter"}, safe_interrupt=True),
            Step(id="wait_render", kind="wait",
                 params={"seconds": 3.0}, safe_interrupt=True),
            Step(id="click_button", kind="click_text",
                 params={"text": button_text, "window": window},
                 expectation={"min_changed": 0.0005, "timeout_s": 2.5},
                 safe_interrupt=True,
                 max_retries=2,
                 recovery=["refocus", "wait_render"]),
            Step(id="wait_result", kind="wait",
                 params={"seconds": 1.5}, safe_interrupt=True),
            Step(id="verify_result", kind="verify_text_visible",
                 params={"text": expected_text, "expect_words": words,
                         "window": window},
                 safe_interrupt=True,
                 max_retries=2,
                 recovery=["refocus", "wait_result"]),
            *_close_own_tab(window, expected_text),
            refocus,
            clear_bar,
        ],
    )


def browser_form_plan(url: str, expected_text: str,
                      field_text: str, field_value: str,
                      button_text: str,
                      expect_words: tuple[str, ...] | None = None) -> Plan:
    """Пятая браузерная задача: ввод текста в поле страницы.

    Навигация та же; дальше цель — метка поля (`click_text`), набор
    значения (`type_text`) и Submit (`click_text`). Результат содержит
    набранное значение и появляется только после клика, поэтому
    OCR-проверка доказывает и ввод, и действие. Новых видов шагов нет.

    `type_name` не помечен safe_interrupt: пауза перед набором потеряла
    бы фокус input (в адресной строке recovery возвращает ctrl+l, а
    здесь — повторный клик по метке). После набора пауза безопасна:
    значение уже в поле, следующий шаг — Submit.
    """
    words = list(expect_words) if expect_words else [
        w for w in expected_text.split() if w]
    window = {"title_words": ["microsoft edge", "edge", "google chrome",
                              "chrome"],
              "processes": ["msedge.exe", "chrome.exe"]}
    tiny = {"min_changed": 0.0002, "timeout_s": 1.5}

    refocus = Step(id="refocus", kind="focus_window", recovery_only=True,
                   params={"window": window})
    clear_bar = Step(id="clear_bar", kind="press_key", recovery_only=True,
                     params={"key": "ctrl+a", "verify": False})
    settle = Step(id="settle", kind="wait", recovery_only=True,
                  params={"seconds": 0.6})
    clear_field = Step(id="clear_field", kind="press_key",
                       recovery_only=True,
                       params={"key": "ctrl+a", "verify": False})
    delete_field = Step(id="delete_field", kind="press_key",
                        recovery_only=True,
                        params={"key": "delete", "verify": False})

    return Plan(
        name="browser_form",
        goal=(f"open the browser, navigate to {url}, type {field_value!r} "
              f"into {field_text!r}, click {button_text!r}, verify "
              f"{expected_text!r}"),
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={"window": window, "search_query": "edge",
                         "settle_seconds": 3.0}),
            _own_tab(window),
            Step(id="focus_address_bar", kind="press_key",
                 params={"key": "ctrl+l", "verify": False},
                 safe_interrupt=True, recovery=["refocus"]),
            Step(id="type_url", kind="type_text",
                 params={"text": url, "window": window, "pace": URL_TYPE_PACE},
                 expectation=tiny, safe_interrupt=True, confidence=0.9,
                 recovery=["refocus", "focus_address_bar", "clear_bar"]),
            Step(id="press_enter", kind="press_key",
                 params={"key": "enter"}, safe_interrupt=True),
            Step(id="wait_render", kind="wait",
                 params={"seconds": 3.0}, safe_interrupt=True),
            Step(id="click_field", kind="click_text",
                 params={"text": field_text, "window": window},
                 expectation={"min_changed": 0.0002, "timeout_s": 2.5},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "settle"]),
            Step(id="type_name", kind="type_text",
                 params={"text": field_value, "window": window},
                 expectation=tiny, safe_interrupt=False, confidence=0.9,
                 recovery=["refocus", "click_field", "clear_field",
                           "delete_field"]),
            Step(id="click_submit", kind="click_text",
                 params={"text": button_text, "window": window},
                 expectation={"min_changed": 0.0005, "timeout_s": 2.5},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "settle"]),
            Step(id="wait_result", kind="wait",
                 params={"seconds": 1.5}, safe_interrupt=True),
            Step(id="verify_result", kind="verify_text_visible",
                 params={"text": expected_text, "expect_words": words,
                         "window": window},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "click_submit", "wait_result"]),
            *_close_own_tab(window, expected_text),
            refocus,
            clear_bar,
            settle,
            clear_field,
            delete_field,
        ],
    )


def browser_form_error_plan(url: str, expected_text: str, error_text: str,
                            field_text: str, wrong_value: str,
                            correct_value: str, button_text: str,
                            expect_words: tuple[str, ...] | None = None,
                            error_words: tuple[str, ...] | None = None
                            ) -> Plan:
    """Шестая браузерная задача: validation → ошибка → исправление.

    Первый Submit отправляет заведомо неверное значение. План проверяет
    видимую ошибку, затем заново фокусирует поле, очищает его и
    отправляет правильное значение; успех доказывает, что ошибка была
    не декоративной, а состояние страницы действительно изменилось.

    `type_wrong`/`type_name` не помечены safe_interrupt: пауза перед
    набором потеряла бы фокус input. Между ними стоит явная очистка
    (`ctrl+a` + `delete`), поэтому повторный набор не дописывает мусор.
    """
    words = list(expect_words) if expect_words else [
        w for w in expected_text.split() if w]
    error_words = list(error_words) if error_words else [
        w for w in error_text.split() if w]
    window = {"title_words": ["microsoft edge", "edge", "google chrome",
                              "chrome"],
              "processes": ["msedge.exe", "chrome.exe"]}
    tiny = {"min_changed": 0.0002, "timeout_s": 1.5}

    refocus = Step(id="refocus", kind="focus_window", recovery_only=True,
                   params={"window": window})
    clear_bar = Step(id="clear_bar", kind="press_key", recovery_only=True,
                     params={"key": "ctrl+a", "verify": False})
    settle = Step(id="settle", kind="wait", recovery_only=True,
                  params={"seconds": 0.6})

    return Plan(
        name="browser_form_error",
        goal=(f"open the browser, navigate to {url}, submit the wrong "
              f"name {wrong_value!r}, verify {error_text!r}, clear it, "
              f"submit {correct_value!r}, verify {expected_text!r}"),
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={"window": window, "search_query": "edge",
                         "settle_seconds": 3.0}),
            _own_tab(window),
            Step(id="focus_address_bar", kind="press_key",
                 params={"key": "ctrl+l", "verify": False},
                 safe_interrupt=True, recovery=["refocus"]),
            Step(id="type_url", kind="type_text",
                 params={"text": url, "window": window, "pace": URL_TYPE_PACE},
                 expectation=tiny, safe_interrupt=True, confidence=0.9,
                 recovery=["refocus", "focus_address_bar", "clear_bar"]),
            Step(id="press_enter", kind="press_key",
                 params={"key": "enter"}, safe_interrupt=True),
            Step(id="wait_render", kind="wait",
                 params={"seconds": 3.0}, safe_interrupt=True),
            Step(id="click_field", kind="click_text",
                 params={"text": field_text, "window": window},
                 expectation={"min_changed": 0.0002, "timeout_s": 2.5},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "settle"]),
            Step(id="type_wrong", kind="type_text",
                 params={"text": wrong_value, "window": window},
                 expectation=tiny, safe_interrupt=False, confidence=0.9,
                 recovery=["refocus", "click_field"]),
            Step(id="click_submit", kind="click_text",
                 params={"text": button_text, "window": window},
                 expectation={"min_changed": 0.0005, "timeout_s": 2.5},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "settle"]),
            Step(id="wait_error", kind="wait",
                 params={"seconds": 1.0}, safe_interrupt=True),
            Step(id="verify_error", kind="verify_text_visible",
                 params={"text": error_text, "expect_words": error_words,
                         "window": window},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "click_submit", "wait_error"]),
            Step(id="click_field_again", kind="click_text",
                 params={"text": field_text, "window": window},
                 expectation={"min_changed": 0.0002, "timeout_s": 2.5},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "settle"]),
            Step(id="clear_field", kind="press_key",
                 params={"key": "ctrl+a", "verify": False}),
            Step(id="delete_field", kind="press_key",
                 params={"key": "delete", "verify": False}),
            Step(id="type_name", kind="type_text",
                 params={"text": correct_value, "window": window},
                 expectation=tiny, safe_interrupt=False, confidence=0.9,
                 recovery=["refocus", "click_field_again", "clear_field",
                           "delete_field"]),
            Step(id="click_submit_again", kind="click_text",
                 params={"text": button_text, "window": window},
                 expectation={"min_changed": 0.0005, "timeout_s": 2.5},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "settle"]),
            Step(id="wait_result", kind="wait",
                 params={"seconds": 1.5}, safe_interrupt=True),
            Step(id="verify_result", kind="verify_text_visible",
                 params={"text": expected_text, "expect_words": words,
                         "window": window},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "click_submit_again", "wait_result"]),
            *_close_own_tab(window, expected_text),
            refocus,
            clear_bar,
            settle,
        ],
    )


def browser_popup_plan(url: str, expected_text: str, banner_text: str,
                       dismiss_text: str, target_text: str,
                       expect_words: tuple[str, ...] | None = None) -> Plan:
    """Седьмая браузерная задача: модальный оверлей закрывает цель.

    Страница открывается с полноэкранным баннером (как cookie-стена на
    настоящем сайте): целевая кнопка ПОД ним, и OCR её не видит, пока
    препятствие не убрано. Сначала Accept, потом цель — главный
    сюрприз реального веба на тех же видах шагов.
    """
    words = list(expect_words) if expect_words else [
        w for w in expected_text.split() if w]
    window = {"title_words": ["microsoft edge", "edge", "google chrome",
                              "chrome"],
              "processes": ["msedge.exe", "chrome.exe"]}

    refocus = Step(id="refocus", kind="focus_window", recovery_only=True,
                   params={"window": window})
    clear_bar = Step(id="clear_bar", kind="press_key", recovery_only=True,
                     params={"key": "ctrl+a", "verify": False})
    settle = Step(id="settle", kind="wait", recovery_only=True,
                  params={"seconds": 0.6})

    return Plan(
        name="browser_popup",
        goal=(f"open the browser, navigate to {url}, dismiss the "
              f"{banner_text!r} overlay via {dismiss_text!r}, click "
              f"{target_text!r}, verify {expected_text!r}"),
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={"window": window, "search_query": "edge",
                         "settle_seconds": 3.0}),
            _own_tab(window),
            Step(id="focus_address_bar", kind="press_key",
                 params={"key": "ctrl+l", "verify": False},
                 safe_interrupt=True, recovery=["refocus"]),
            Step(id="type_url", kind="type_text",
                 params={"text": url, "window": window, "pace": URL_TYPE_PACE},
                 expectation={"min_changed": 0.0002, "timeout_s": 1.5},
                 safe_interrupt=True, confidence=0.9,
                 recovery=["refocus", "focus_address_bar", "clear_bar"]),
            Step(id="press_enter", kind="press_key",
                 params={"key": "enter"}, safe_interrupt=True),
            Step(id="wait_render", kind="wait",
                 params={"seconds": 3.0}, safe_interrupt=True),
            Step(id="click_dismiss", kind="click_text",
                 params={"text": dismiss_text, "window": window},
                 expectation={"min_changed": 0.0005, "timeout_s": 2.5},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "settle"]),
            Step(id="wait_banner", kind="wait",
                 params={"seconds": 1.0}, safe_interrupt=True),
            Step(id="click_target", kind="click_text",
                 params={"text": target_text, "window": window},
                 expectation={"min_changed": 0.0005, "timeout_s": 2.5},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "settle"]),
            Step(id="wait_result", kind="wait",
                 params={"seconds": 1.0}, safe_interrupt=True),
            Step(id="verify_result", kind="verify_text_visible",
                 params={"text": expected_text, "expect_words": words,
                         "window": window},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "click_target", "wait_result"]),
            *_close_own_tab(window, expected_text),
            refocus,
            clear_bar,
            settle,
        ],
    )


def browser_404_plan(url: str, expected_text: str,
                     expect_words: tuple[str, ...] | None = None) -> Plan:
    """Восьмая браузерная задача: честное поражение на странице «404».

    Целевой фразы на странице НЕТ вовсе — финальная verify-проверка
    обязана упасть с диагнозом «какие слова не видны», и план
    заканчивается ScenarioFailed, а не беспорядочными кликами по чему
    попало. Headless-гвардия молчит (как у всех verify), поэтому живой
    отказ — за живым прогоном.
    """
    words = list(expect_words) if expect_words else [
        w for w in expected_text.split() if w]
    window = {"title_words": ["microsoft edge", "edge", "google chrome",
                              "chrome"],
              "processes": ["msedge.exe", "chrome.exe"]}

    refocus = Step(id="refocus", kind="focus_window", recovery_only=True,
                   params={"window": window})
    clear_bar = Step(id="clear_bar", kind="press_key", recovery_only=True,
                     params={"key": "ctrl+a", "verify": False})
    settle = Step(id="settle", kind="wait", recovery_only=True,
                  params={"seconds": 0.6})

    return Plan(
        name="browser_404",
        goal=(f"open the browser, navigate to {url}, verify "
              f"{expected_text!r} — the phrase is intentionally absent, "
              f"the plan must fail honestly"),
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={"window": window, "search_query": "edge",
                         "settle_seconds": 3.0}),
            _own_tab(window),
            Step(id="focus_address_bar", kind="press_key",
                 params={"key": "ctrl+l", "verify": False},
                 safe_interrupt=True, recovery=["refocus"]),
            Step(id="type_url", kind="type_text",
                 params={"text": url, "window": window, "pace": URL_TYPE_PACE},
                 expectation={"min_changed": 0.0002, "timeout_s": 1.5},
                 safe_interrupt=True, confidence=0.9,
                 recovery=["refocus", "focus_address_bar", "clear_bar"]),
            Step(id="press_enter", kind="press_key",
                 params={"key": "enter"}, safe_interrupt=True),
            Step(id="wait_render", kind="wait",
                 params={"seconds": 3.0}, safe_interrupt=True),
            Step(id="verify_target", kind="verify_text_visible",
                 params={"text": expected_text, "expect_words": words,
                         "window": window},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "wait_render"]),
            *_close_own_tab(window, expected_text),
            refocus,
            clear_bar,
            settle,
        ],
    )


def browser_scroll_plan(url: str, expected_text: str, target_text: str,
                        expect_words: tuple[str, ...] | None = None) -> Plan:
    """Девятая браузерная задача: контент ниже сгиба.

    Целевая кнопка на 1600px ниже заголовка — без прокрутки для OCR её
    не существует. End прыгает в низ страницы, клик и проверка
    доказывают, что планер доставает невидимый по умолчанию контент;
    recovery повторяет прокрутку перед повторным поиском.
    """
    words = list(expect_words) if expect_words else [
        w for w in expected_text.split() if w]
    window = {"title_words": ["microsoft edge", "edge", "google chrome",
                              "chrome"],
              "processes": ["msedge.exe", "chrome.exe"]}

    refocus = Step(id="refocus", kind="focus_window", recovery_only=True,
                   params={"window": window})
    clear_bar = Step(id="clear_bar", kind="press_key", recovery_only=True,
                     params={"key": "ctrl+a", "verify": False})
    settle = Step(id="settle", kind="wait", recovery_only=True,
                  params={"seconds": 0.6})

    return Plan(
        name="browser_scroll",
        goal=(f"open the browser, navigate to {url}, scroll to the "
              f"bottom, click {target_text!r}, verify {expected_text!r}"),
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={"window": window, "search_query": "edge",
                         "settle_seconds": 3.0}),
            _own_tab(window),
            Step(id="focus_address_bar", kind="press_key",
                 params={"key": "ctrl+l", "verify": False},
                 safe_interrupt=True, recovery=["refocus"]),
            Step(id="type_url", kind="type_text",
                 params={"text": url, "window": window, "pace": URL_TYPE_PACE},
                 expectation={"min_changed": 0.0002, "timeout_s": 1.5},
                 safe_interrupt=True, confidence=0.9,
                 recovery=["refocus", "focus_address_bar", "clear_bar"]),
            Step(id="press_enter", kind="press_key",
                 params={"key": "enter"}, safe_interrupt=True),
            Step(id="wait_render", kind="wait",
                 params={"seconds": 3.0}, safe_interrupt=True),
            Step(id="scroll_bottom", kind="press_key",
                 params={"key": "end", "verify": False},
                 safe_interrupt=True),
            Step(id="wait_scroll", kind="wait",
                 params={"seconds": 1.0}, safe_interrupt=True),
            Step(id="click_target", kind="click_text",
                 params={"text": target_text, "window": window},
                 expectation={"min_changed": 0.0005, "timeout_s": 2.5},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "scroll_bottom", "settle"]),
            Step(id="wait_result", kind="wait",
                 params={"seconds": 1.0}, safe_interrupt=True),
            Step(id="verify_result", kind="verify_text_visible",
                 params={"text": expected_text, "expect_words": words,
                         "window": window},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "click_target", "wait_result"]),
            *_close_own_tab(window, expected_text),
            refocus,
            clear_bar,
            settle,
        ],
    )


def browser_slow_plan(url: str, expected_text: str, target_text: str,
                      expect_words: tuple[str, ...] | None = None) -> Plan:
    """Десятая браузерная задача: страница грузится медленно.

    Кнопка появляется через несколько секунд после загрузки — первый
    взгляд её честно не видит: шаг клика падает (PlanStepFailed), recovery
    ждёт, взгляд повторяется. Терпение доказано событиями, а не кликами
    вслепую.

    Один кадр на попытку (capture_retries=1): иначе три кадра внутри
    шага сами пережидают задержку, и ожидание не попадает в лог.
    Расчёт со страницей browser_slow: первый взгляд — через 3 с после
    Enter, кнопка — через 5 с; пауза 3.5 с выводит второй взгляд на 8 с
    и позже, третья попытка страхует медленную загрузку страницы. Поиск
    первого взгляда ограничен 1.5 с (живой прогон 2026-11-23: честный
    промах искал кнопку в кадре, где её нет, все 6 с бюджета).
    """
    words = list(expect_words) if expect_words else [
        w for w in expected_text.split() if w]
    window = {"title_words": ["microsoft edge", "edge", "google chrome",
                              "chrome"],
              "processes": ["msedge.exe", "chrome.exe"]}

    refocus = Step(id="refocus", kind="focus_window", recovery_only=True,
                   params={"window": window})
    clear_bar = Step(id="clear_bar", kind="press_key", recovery_only=True,
                     params={"key": "ctrl+a", "verify": False})
    settle = Step(id="settle", kind="wait", recovery_only=True,
                  params={"seconds": 0.6})

    return Plan(
        name="browser_slow",
        goal=(f"open the browser, navigate to {url}, wait for the slow "
              f"{target_text!r} button to appear, click it, verify "
              f"{expected_text!r}"),
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={"window": window, "search_query": "edge",
                         "settle_seconds": 3.0}),
            _own_tab(window),
            Step(id="focus_address_bar", kind="press_key",
                 params={"key": "ctrl+l", "verify": False},
                 safe_interrupt=True, recovery=["refocus"]),
            Step(id="type_url", kind="type_text",
                 params={"text": url, "window": window, "pace": URL_TYPE_PACE},
                 expectation={"min_changed": 0.0002, "timeout_s": 1.5},
                 safe_interrupt=True, confidence=0.9,
                 recovery=["refocus", "focus_address_bar", "clear_bar"]),
            Step(id="press_enter", kind="press_key",
                 params={"key": "enter"}, safe_interrupt=True),
            Step(id="wait_render", kind="wait",
                 params={"seconds": 3.0}, safe_interrupt=True),
            Step(id="click_target", kind="click_text",
                 params={"text": target_text, "window": window,
                         "capture_retries": 1, "locate_budget_ms": 1500.0},
                 expectation={"min_changed": 0.0005, "timeout_s": 2.5},
                 safe_interrupt=True, max_retries=3,
                 recovery=["refocus", "wait_button"]),
            Step(id="wait_result", kind="wait",
                 params={"seconds": 1.0}, safe_interrupt=True),
            Step(id="verify_result", kind="verify_text_visible",
                 params={"text": expected_text, "expect_words": words,
                         "window": window},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "click_target", "wait_result"]),
            *_close_own_tab(window, expected_text),
            refocus,
            Step(id="wait_button", kind="wait", recovery_only=True,
                 params={"seconds": 3.5}),
            clear_bar,
            settle,
        ],
    )


def browser_many_similar_plan(url: str, expected_text: str,
                              target_text: str, anchor_text: str,
                              expect_words: tuple[str, ...] | None = None
                              ) -> Plan:
    """Одиннадцатая браузерная задача: восемь одинаковых кнопок.

    Кнопки «Open» неразличимы для OCR — их различают только заголовки
    карточек («Item 3»). click_text с params.anchor берёт не первую
    надпись в кадре, а ближайшую к якорю. Клик не по той карточке
    показывает «Wrong choice», и проверка это ловит.
    """
    words = list(expect_words) if expect_words else [
        w for w in expected_text.split() if w]
    window = {"title_words": ["microsoft edge", "edge", "google chrome",
                              "chrome"],
              "processes": ["msedge.exe", "chrome.exe"]}

    refocus = Step(id="refocus", kind="focus_window", recovery_only=True,
                   params={"window": window})
    clear_bar = Step(id="clear_bar", kind="press_key", recovery_only=True,
                     params={"key": "ctrl+a", "verify": False})
    settle = Step(id="settle", kind="wait", recovery_only=True,
                  params={"seconds": 0.6})

    return Plan(
        name="browser_many_similar",
        goal=(f"open the browser, navigate to {url}, click "
              f"{target_text!r} in the card {anchor_text!r} (the buttons "
              f"are identical), verify {expected_text!r}"),
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={"window": window, "search_query": "edge",
                         "settle_seconds": 3.0}),
            _own_tab(window),
            Step(id="focus_address_bar", kind="press_key",
                 params={"key": "ctrl+l", "verify": False},
                 safe_interrupt=True, recovery=["refocus"]),
            Step(id="type_url", kind="type_text",
                 params={"text": url, "window": window, "pace": URL_TYPE_PACE},
                 expectation={"min_changed": 0.0002, "timeout_s": 1.5},
                 safe_interrupt=True, confidence=0.9,
                 recovery=["refocus", "focus_address_bar", "clear_bar"]),
            Step(id="press_enter", kind="press_key",
                 params={"key": "enter"}, safe_interrupt=True),
            Step(id="wait_render", kind="wait",
                 params={"seconds": 3.0}, safe_interrupt=True),
            Step(id="click_target", kind="click_text",
                 params={"text": target_text, "anchor": anchor_text,
                         "window": window},
                 expectation={"min_changed": 0.0005, "timeout_s": 2.5},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "settle"]),
            Step(id="wait_result", kind="wait",
                 params={"seconds": 1.0}, safe_interrupt=True),
            Step(id="verify_result", kind="verify_text_visible",
                 params={"text": expected_text, "expect_words": words,
                         "window": window},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "click_target", "wait_result"]),
            *_close_own_tab(window, expected_text),
            refocus,
            clear_bar,
            settle,
        ],
    )


def browser_tabs_plan(work_url: str, work_text: str,
                      other_url: str, other_text: str) -> Plan:
    """Одиннадцатая браузерная задача: вежливость с вкладками.

    Сначала своя рабочая вкладка, затем вторая — она изображает вкладку,
    открытую человеком (в настоящем браузере она уже есть, план её не
    открывал). Нейро возвращается на рабочую (ctrl+shift+tab — соседняя
    слева и в Edge, где вкладки листаются по порядку, и в Chrome с
    порядком «недавние»: обе её вкладки соседние), закрывает её, читает,
    что чужая вкладка цела, и закрывает вторую — тоже свою. Страницы
    выглядят по-разному (белая и тёмная), поэтому смена вкладки видна
    по экрану и ctrl+shift+tab не повторяется вслепую.

    Закрыть чужую вкладку план не может: ctrl+w стоит только на шагах
    с only_if_text, то есть на вкладке, чей текст она только что видела.
    Проваленный план оставляет вкладки открытыми.
    """
    window = {"title_words": ["microsoft edge", "edge", "google chrome",
                              "chrome"],
              "processes": ["msedge.exe", "chrome.exe"]}
    tiny = {"min_changed": 0.0002, "timeout_s": 1.5}

    refocus = Step(id="refocus", kind="focus_window", recovery_only=True,
                   params={"window": window})
    clear_bar = Step(id="clear_bar", kind="press_key", recovery_only=True,
                     params={"key": "ctrl+a", "verify": False})

    def opened(tag: str, url: str, text: str) -> list[Step]:
        """Своя вкладка → адресная строка → ссылка → Enter → проверка."""
        focus = f"focus_address_bar{tag}"
        type_url = f"type_url{tag}"
        return [
            _own_tab(window, tag),
            Step(id=focus, kind="press_key",
                 params={"key": "ctrl+l", "verify": False},
                 safe_interrupt=True, recovery=["refocus"]),
            Step(id=type_url, kind="type_text",
                 params={"text": url, "window": window,
                         "pace": URL_TYPE_PACE},
                 expectation=tiny, safe_interrupt=True, confidence=0.9,
                 recovery=["refocus", focus, "clear_bar"]),
            Step(id=f"press_enter{tag}", kind="press_key",
                 params={"key": "enter"}, safe_interrupt=True),
            Step(id=f"wait_render{tag}", kind="wait",
                 params={"seconds": 1.5}, safe_interrupt=True),
            Step(id=f"verify_page{tag}", kind="verify_text_visible",
                 params={"text": text, "window": window},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", focus, "clear_bar", type_url,
                           f"press_enter{tag}", f"wait_render{tag}"]),
        ]

    return Plan(
        name="browser_tabs",
        goal=(f"open the browser, open {work_url!r} and {other_url!r} in "
              f"own tabs, switch back, close only the own tabs, verify "
              f"the other page intact"),
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={"window": window, "search_query": "edge",
                         "settle_seconds": 3.0}),
            *opened("", work_url, work_text),
            *opened("_2", other_url, other_text),
            Step(id="back_to_work_tab", kind="press_key",
                 params={"key": "ctrl+shift+tab", "window": window},
                 expectation={"min_changed": 0.03, "timeout_s": 2.5},
                 safe_interrupt=True, recovery=["refocus"]),
            *_close_own_tab(window, work_text),
            Step(id="wait_tab_return", kind="wait",
                 params={"seconds": 0.8}, safe_interrupt=True),
            Step(id="verify_other_intact", kind="verify_text_visible",
                 params={"text": other_text, "window": window},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus"]),
            *_close_own_tab(window, other_text, "_2"),
            refocus,
            clear_bar,
        ],
    )


def browser_find_plan(url: str, target_text: str,
                      expect_words: tuple[str, ...] | None = None,
                      max_pages: int = SCROLL_MAX_PAGES) -> Plan:
    """Тринадцатая браузерная задача: нужное место на длинной странице.

    Где именно фраза, план не знает — scroll_to_text листает страницу,
    пока она не появится на экране, verify_text_visible подтверждает
    своим взглядом. Одна фраза и для поиска, и для проверки.

    У шага поиска одна попытка и нет recovery: повтор начинался бы с
    низа страницы, где взгляд и остановился. Если проверка после
    находки не увидела фразу (контент догрузился и уехал), recovery
    ведёт поиск дальше с текущего места.
    """
    words = list(expect_words) if expect_words else [
        w for w in target_text.split() if w]
    window = {"title_words": ["microsoft edge", "edge", "google chrome",
                              "chrome"],
              "processes": ["msedge.exe", "chrome.exe"]}

    refocus = Step(id="refocus", kind="focus_window", recovery_only=True,
                   params={"window": window})
    clear_bar = Step(id="clear_bar", kind="press_key", recovery_only=True,
                     params={"key": "ctrl+a", "verify": False})

    return Plan(
        name="browser_find",
        goal=(f"open the browser, navigate to {url}, page down until "
              f"{target_text!r} is on screen, verify it"),
        steps=[
            Step(id="launch", kind="launch_or_focus", safe_interrupt=True,
                 params={"window": window, "search_query": "edge",
                         "settle_seconds": 3.0}),
            _own_tab(window),
            Step(id="focus_address_bar", kind="press_key",
                 params={"key": "ctrl+l", "verify": False},
                 safe_interrupt=True, recovery=["refocus"]),
            Step(id="type_url", kind="type_text",
                 params={"text": url, "window": window, "pace": URL_TYPE_PACE},
                 expectation={"min_changed": 0.0002, "timeout_s": 1.5},
                 safe_interrupt=True, confidence=0.9,
                 recovery=["refocus", "focus_address_bar", "clear_bar"]),
            Step(id="press_enter", kind="press_key",
                 params={"key": "enter"}, safe_interrupt=True),
            Step(id="wait_render", kind="wait",
                 params={"seconds": 3.0}, safe_interrupt=True),
            Step(id="find_place", kind="scroll_to_text",
                 params={"text": target_text, "expect_words": words,
                         "window": window, "max_pages": max_pages},
                 safe_interrupt=True, max_retries=1),
            Step(id="verify_place", kind="verify_text_visible",
                 params={"text": target_text, "expect_words": words,
                         "window": window},
                 safe_interrupt=True, max_retries=2,
                 recovery=["refocus", "find_place"]),
            *_close_own_tab(window, target_text),
            refocus,
            clear_bar,
        ],
    )
