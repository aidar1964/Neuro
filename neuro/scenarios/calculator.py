"""neuro.scenarios.calculator — эталонный сценарий Phase 1 (§30).

Win → «калькулятор» → Enter → фокус → Scientific → очистка
→ 4 → 0 → cos → = → чтение → сверка с math.cos(radians(40)).

ВАЖНО (живой прогон): trig-кнопки ПОСТФИКСНЫЕ — нажатие cos
мгновенно применяет функцию к значению дисплея. Спека обновлена
задним числом (§30 changelog).

Устойчивость к состояниям живого стола (матрица проверок):
- зомби-окна → scoped-поиск в foreground;
- свёрнутое/перекрытое окно → гвардия фокуса ДО стабилизации;
- анимация окна/флайаута → клик только по стабильным координатам;
- липкие 2nd/hyp флайаута → сброс по ToggleState ВНУТРИ флайаута
  (элементы существуют только при открытом флайауте; главнопанельный
  shiftButton на cos не влияет и не матчится — у таргетов гвардий
  нет имён, только automation_id, против ложного матча по имени);
- RAD → телеметрия имени degButton + финальная математика как судья
  (семантика имени подтверждается визуально, автоправка — после).
Headless-тесты — прежний линейный путь, гвардии молчат.
"""
from __future__ import annotations

import asyncio
import math
import re
import time
from typing import Literal

from neuro.body.display_ocr import DisplayOcrError
from neuro.body.display_ocr import TesseractDisplayReader
from neuro.body.locator import Target
from neuro.body.sandbox import Action, ActionType
from neuro.body.verify import Expectation
from neuro.scenarios.base import ScenarioContext, ScenarioError

TOGGLE_NAV = Target(automation_id="TogglePaneButton")
SCIENTIFIC = Target(automation_id="Scientific",
                    names=("Инженерный Калькулятор", "Scientific"))
TRIG_MENU = Target(automation_id="trigButton",
                   names=("Тригонометрия", "Trigonometry"))
COS = Target(automation_id="cosButton",
             names=("Косинус", "cos", "Cos"))
EQUALS = Target(automation_id="equalButton",
                names=("=", "Equals", "Равно"))
DISPLAY = Target(automation_id="CalculatorResults")

# Гвардии флайаута: БЕЗ имён — только aid. 'Обратная функция' носят
# ДВЕ кнопки (shiftButton на панели и trigShiftButton во флайауте),
# матч по имени дал бы ложное срабатывание на не ту.
TRIG_2ND = Target(automation_id="trigShiftButton")
TRIG_HYP = Target(automation_id="hypShiftButton")  # подтверждено дампом

# Единица угла: активная вкладка единственная (degButton ⇔ DEG,
# radButton ⇔ RAD — инвариант датасета 2026-10-03). Порядок проверки
# важен: «GRAD» содержит «rad», поэтому GRAD проверяется раньше RAD.
DEG_BUTTON = Target(automation_id="degButton")
GRAD_BUTTON = Target(automation_id="gradButton")
RAD_BUTTON = Target(automation_id="radButton")
ANGLE_UNIT = DEG_BUTTON  # прежнее имя (телеметрия/совместимость)
ANGLE_UNITS: tuple[tuple[Target, str], ...] = (
    (DEG_BUTTON, "DEG"),
    (GRAD_BUTTON, "GRAD"),
    (RAD_BUTTON, "RAD"),
)

CALC_WINDOW_TITLE = "Калькулятор"
ANGLE_DEG = 40
TOLERANCE = 1e-9
EyesMode = Literal["uia", "ocr", "vision"]

# Набор цифры меняет доли процента экрана: ниже дефолта 0.001,
# но выше NO_CHANGE_FLOOR (verify.FLOOR = 0.0002).
TINY_CHANGE = Expectation(region=None, min_changed=0.0005, timeout_s=1.5)


def _parse_display(text: str | None) -> float:
    if not text:
        raise ScenarioError("calculator: display text unavailable")
    m = re.search(r"[-+−]?\d[\d.,\s\u00a0]*", text)
    if not m:
        raise ScenarioError(f"calculator: no number in {text!r}")
    value = re.sub(r"\s+", "", m.group(0)).replace("−", "-")
    try:
        return float(value.replace(",", "."))
    except ValueError as exc:
        raise ScenarioError(
            f"calculator: could not parse OCR result {text!r}"
        ) from exc


def _is_live(ctx: ScenarioContext) -> bool:
    return bool(getattr(ctx.find, "is_live", False))


async def _locate_fg(ctx: ScenarioContext, target: Target):
    """locate в foreground-окне. Фейки — откат к глобальному locate."""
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
    """ToggleState в foreground (True=On). Фейки — None: гвардии молчат."""
    fn = getattr(ctx.find, "read_toggle_in_foreground", None)
    if fn is None:
        return None
    return await asyncio.to_thread(fn, target)


async def _click_fg(ctx: ScenarioContext, target: Target,
                    expectation: Expectation, step: str):
    """locate (scoped) → клик → verify."""
    rect = await _locate_fg(ctx, target)
    if rect is None:
        raise ScenarioError(
            f"{step}: target not found in foreground — {target}")
    cx, cy = rect.center
    await ctx.step(Action(type=ActionType.MOUSE_CLICK, x=cx, y=cy),
                   expectation, step)
    return rect


async def _pane_open(ctx: ScenarioContext) -> bool | None:
    """Открыта ли панель навигации — по имени гамбургера
    ('Закрыть навигацию' = открыта). None = прочесть не удалось."""
    rect = await _locate_fg(ctx, TOGGLE_NAV)
    if rect is None:
        return None
    name = (await _read_fg(ctx, TOGGLE_NAV) or "").casefold()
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


async def _clear_display(ctx: ScenarioContext, expectation: Expectation) -> None:
    try:
        text = await _read_fg(ctx, DISPLAY)
    except RuntimeError:
        # Дисплей не читается (пустые OCR-кадры стартового «0») —
        # Esc безопаснее: остаток выражения опаснее лишнего нажатия.
        text = None
    if text:
        try:
            if abs(_parse_display(text)) <= TOLERANCE:
                await ctx.emit_event(
                    "ScenarioStep",
                    step="clear_display",
                    phase="skipped",
                    reason="display_already_zero",
                )
                return
        except ScenarioError:
            pass
    await ctx.step(
        Action(type=ActionType.KEY_PRESS, key="esc"),
        expectation,
        "clear_display",
    )


def _window_cloaked(hwnd) -> bool:
    """DWM-флаг «cloaked»: зависшие невидимые фреймы UWP-приложений
    (кейс 2026-11-18: ApplicationFrameHost-призрак с заголовком
    «Калькулятор» после закрытия настоящего калькулятора получал
    фокус вместо него)."""
    try:
        import ctypes

        value = ctypes.c_int(0)
        ctypes.windll.dwmapi.DwmGetWindowAttribute(
            hwnd, 14,  # DWMWA_CLOAKED
            ctypes.byref(value), ctypes.sizeof(value))
        return bool(value.value)
    except Exception:
        return False


def _calculator_title_match(title: str) -> bool:
    """Целое слово «калькулятор»/«calculator» в заголовке: «calculator.py»
    в заголовке VS Code не калькулятор (кейс дампа 2026-11-16)."""
    return _title_matches_words(title, ("калькулятор", "calculator"))


def _title_matches_words(title: str, words: tuple[str, ...]) -> bool:
    """Целое слово (одно из) в заголовке: за словом должен быть пробел
    или конец строки — «calculator.py» не матчится, «ЖОПА и еще 1
    страница» не матчится ни с чем калькуляторным."""
    pattern = r"(?:^|\s)(" + "|".join(re.escape(w) for w in words) + r")(?:\s|$)"
    return bool(re.search(pattern, title, re.IGNORECASE))


# UWP-калькулятор хостится под одним из этих процессов; заголовок
# ApplicationFrameHost общий для всех UWP-окон, поэтому проверяется
# СОВМЕСТНО с заголовком (кейс 2026-11-18: окно VS Code с «calculator»
# в заголовке получило фокус, песочница отбила 8 кликов code.exe).
_CALCULATOR_PROCESSES = (
    "calculatorapp.exe",
    "calc.exe",
    "applicationframehost.exe",
)


def _is_calculator_window(title: str, process: str) -> bool:
    """ApplicationFrameHost хостит ВСЕ UWP-приложения (кейс 2026-11-18:
    окно чата с «Калькулятор» в тексте получило фокус). Для хоста
    заголовок обязан НАЧИНАТЬСЯ с «Калькулятор» — у настоящего
    калькулятора он всегда так («Калькулятор», «2 — Калькулятор»)."""
    if process.casefold() == "applicationframehost.exe":
        return title.strip().casefold().startswith("калькулятор")
    return (_calculator_title_match(title)
            and _process_matches(process, _CALCULATOR_PROCESSES))


def _process_matches(process: str, processes: tuple[str, ...]) -> bool:
    return process.casefold() in tuple(p.casefold() for p in processes)


def _find_existing_window(title_words: tuple[str, ...],
                          processes: tuple[str, ...]):
    """Верхнее видимое окно приложения (Win32 z-order) или None.

    Live-only (win32). Целое слово в заголовке + процесс окна —
    обобщение калькуляторной версии для любых задач планера.
    """
    try:
        import win32gui
        import win32process

        found: list[int] = []

        def _collect(hwnd, _acc):
            # Свёрнутые окна ВКЛЮЧАЮТСЯ: «приготовленное окно важнее
            # нового» (жалоба 2026-11-18 — свёрнутый Блокнот не был
            # найден, открылся второй экземпляр). Разворот делает
            # _focus_window.
            if (not win32gui.IsWindowVisible(hwnd)
                    or _window_cloaked(hwnd)):
                return
            title = win32gui.GetWindowText(hwnd) or ""
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                import psutil

                process = psutil.Process(pid).name()
            except Exception:
                process = ""
            if (_title_matches_words(title, tuple(title_words))
                    and _process_matches(process, tuple(processes))):
                found.append(hwnd)

        win32gui.EnumWindows(_collect, None)
        return found[0] if found else None
    except Exception:
        return None


def _window_looks_like_calculator(hwnd) -> bool:
    """Последняя проверка кандидата: заголовок и процесс могут врать
    (кейс 2026-11-18: ApplicationFrameHost-фрейм «Калькулятор» показывал
    текст чата). Характерный признак UI — гамбургер в левом верхнем
    углу (детектор Phase 2: 34/34 на калькуляторе, 0 FP на чужих окнах).
    """
    try:
        import win32gui

        from neuro.body.locator import Rect
        from neuro.body.visual_target import find_calculator_menu_icons

        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        if right <= left or bottom <= top:
            return False

        import mss

        with mss.MSS() as capture:
            raw = capture.grab({
                "left": max(0, left),
                "top": max(0, top),
                "width": right - left,
                "height": bottom - top,
            })
        from PIL import Image

        image = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        return bool(find_calculator_menu_icons(image))
    except Exception:
        return False


def _find_existing_calculator():
    """Верхнее ВИДИМОЕ окно настоящего калькулятора (Win32 z-order)
    или None.

    Live-only (win32). Заголовок+процесс — necessary, но не enough:
    фрейм ApplicationFrameHost с «Калькулятор» в заголовке мог быть
    чем угодно (кейс 2026-11-18: финальная проверка — гамбургер).
    """
    try:
        import win32gui
        import win32process

        found: list[int] = []

        def _collect(hwnd, _acc):
            if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
                return
            title = win32gui.GetWindowText(hwnd) or ""
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                import psutil

                process = psutil.Process(pid).name()
            except Exception:
                process = ""
            if _is_calculator_window(title, process):
                found.append(hwnd)

        win32gui.EnumWindows(_collect, None)
        for hwnd in found:
            if _window_looks_like_calculator(hwnd):
                return hwnd
        return None
    except Exception:
        return None


async def _focus_window(ctx: ScenarioContext, hwnd) -> bool:
    """Поднять конкретное окно: SW_RESTORE если свёрнуто,
    SetForegroundWindow, при отказе — клик по заголовку, перепроверка."""
    import win32gui

    def _is_foreground() -> bool:
        try:
            return int(win32gui.GetForegroundWindow()) == int(hwnd)
        except Exception:
            return False

    def _raise() -> bool:
        try:
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
                time.sleep(0.4)
                if win32gui.IsIconic(hwnd):
                    return False
            try:
                # Поднять наверх стопки БЕЗ клика: клик по заголовку
                # накрытого окна попадает в то, что сверху (кейс
                # 2026-11-18: 4 блокировки code.exe песочницей).
                win32gui.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0003)
            except Exception:
                pass
            try:
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
            return True
        except Exception:
            return False

    if await asyncio.to_thread(_is_foreground):
        return True
    if not await asyncio.to_thread(_raise):
        return False
    await asyncio.sleep(0.2)
    if await asyncio.to_thread(_is_foreground):
        return True
    try:
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    except Exception:
        return False
    if right <= left or bottom <= top:
        return False
    await ctx.body.execute(Action(
        type=ActionType.MOUSE_CLICK,
        x=(left + right) // 2,
        y=top + 18,
    ))
    await asyncio.sleep(0.3)
    if not await asyncio.to_thread(_is_foreground):
        try:
            win32gui.SetForegroundWindow(hwnd)
            await asyncio.sleep(0.3)
        except Exception:
            pass
    return await asyncio.to_thread(_is_foreground)


def _clamp_rect_to_monitor(rect, monitor):
    """Сдвинуть прямоугольник внутрь монитора. Возврат (новый rect,
    изменился ли). Окно шире/выше монитора не трогаем — не помещается.
    """
    left, top, right, bottom = rect
    mon_left, mon_top, mon_right, mon_bottom = monitor
    width, height = right - left, bottom - top
    if width > mon_right - mon_left or height > mon_bottom - mon_top:
        return rect, False
    new_left = max(mon_left, min(left, mon_right - width))
    new_top = max(mon_top, min(top, mon_bottom - height))
    if (new_left, new_top) == (left, top):
        return rect, False
    return (new_left, new_top, new_left + width, new_top + height), True


async def _ensure_window_on_screen(ctx: ScenarioContext, hwnd) -> None:
    """Кейс 2026-11-18 (матрица №3): окно свисало за левый край
    (~-164px) — кламп захвата к монитору терял левую полосу UI
    (Тригонометрия/DEG/x² «не найдены», сценарий пал на press_cos).
    Сдвигаем окно целиком на монитор; событие хранит координаты."""
    import win32api
    import win32con
    import win32gui

    def _adjust():
        try:
            rect = tuple(int(v) for v in win32gui.GetWindowRect(hwnd))
            monitor = win32api.MonitorFromWindow(
                hwnd, win32con.MONITOR_DEFAULTTONEAREST)
            bounds = tuple(int(v) for v in win32api.GetMonitorInfo(
                monitor)["Monitor"])
        except Exception:
            return None
        new_rect, changed = _clamp_rect_to_monitor(rect, bounds)
        if not changed:
            return None
        try:
            win32gui.SetWindowPos(
                hwnd, 0, new_rect[0], new_rect[1], 0, 0,
                win32con.SWP_NOSIZE | win32con.SWP_NOZORDER)
        except Exception:
            return None
        return {"from": list(rect), "to": list(new_rect)}

    adjustment = await asyncio.to_thread(_adjust)
    if adjustment:
        await ctx.emit_event("WindowOnScreenAdjusted", **adjustment)


async def _ensure_app_focus(ctx: ScenarioContext,
                            title_words: tuple[str, ...],
                            processes: tuple[str, ...]) -> bool:
    """Поднять окно приложения по заголовку+процессу: свёрнутое —
    восстановить, фоновое — наверх. Обобщение фокус-гвардии для
    любых задач планера (не только калькулятора)."""
    import win32gui
    import win32process

    def _find():
        found: list[int] = []

        def _collect(hwnd, _acc):
            # Свёрнутые включаются: _focus_window их разворачивает.
            if (not win32gui.IsWindowVisible(hwnd)
                    or _window_cloaked(hwnd)):
                return
            title = win32gui.GetWindowText(hwnd) or ""
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                import psutil

                process = psutil.Process(pid).name()
            except Exception:
                process = ""
            if (_title_matches_words(title, tuple(title_words))
                    and _process_matches(process, tuple(processes))):
                found.append(hwnd)

        win32gui.EnumWindows(_collect, None)
        return found[0] if found else None

    hwnd = await asyncio.to_thread(_find)
    if not hwnd:
        return False
    return await _focus_window(ctx, hwnd)


async def _angle_unit_state(ctx: ScenarioContext):
    """Активная единица угла: (состояние, прямоугольник вкладки).

    Состояние определяется тем, КАКАЯ цель найдена (UIA экспонирует
    aid только активной; vision матчит видимый текст по _LABELS),
    а не текстом имени — его семантика ненадёжна (§30).
    """
    for target, state in ANGLE_UNITS:
        rect = await _locate_fg(ctx, target)
        if rect is None:
            continue
        return state, rect
    return None, None


async def _ensure_calculator_focus(ctx: ScenarioContext) -> bool:
    """Foreground = калькулятор И он наверху стопки? Если нет —
    SW_RESTORE (свёрнутое), SetForegroundWindow (подъём стопки),
    клик по заголовку и перепроверка. Live-only (win32)."""
    import win32gui

    def _fg_is_calc() -> bool:
        try:
            return CALC_WINDOW_TITLE in (
                win32gui.GetWindowText(win32gui.GetForegroundWindow()) or "")
        except Exception:
            return False

    def _activate_and_point():
        try:
            hwnd = win32gui.FindWindow(None, CALC_WINDOW_TITLE)
            if not hwnd:
                return None
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
                time.sleep(0.5)
                if win32gui.IsIconic(hwnd):
                    return None
            # Поднять наверх стопки: клик по координатам попадает в
            # окно, которое ВИСИТ ПОВЕРХ (probe: 'Chrome Legacy Window').
            try:
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
            time.sleep(0.2)
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            if r <= l or b <= t:
                return None
            return (l + r) // 2, t + 18
        except Exception:
            return None

    if await asyncio.to_thread(_fg_is_calc):
        return True
    point = await asyncio.to_thread(_activate_and_point)
    if point is None:
        return False
    x, y = point
    await ctx.body.execute(Action(type=ActionType.MOUSE_CLICK, x=x, y=y))
    await asyncio.sleep(0.3)
    if not await asyncio.to_thread(_fg_is_calc):
        try:
            hwnd = win32gui.FindWindow(None, CALC_WINDOW_TITLE)
            if hwnd:
                win32gui.SetForegroundWindow(hwnd)
                await asyncio.sleep(0.3)
        except Exception:
            pass
    return await asyncio.to_thread(_fg_is_calc)


async def run(
    ctx: ScenarioContext,
    *,
    eyes: EyesMode = "uia",
    display_reader: TesseractDisplayReader | None = None,
    resume_index: int = 0,
    memory=None,
    emotion_engine=None,
    angle: int = 40,
    thoughts_path=None,
) -> float:
    """Эталонный сценарий = декларативный план (neuro.cognition, Phase 3).

    Планирование: цель -> шаги плана (calculator_plan), строгая валидация,
    PlanExecutor исполняет шаги через существующий body/ActionQueue.
    Поведение и события живого прогона сохранены (ExistingWindowFocused,
    WindowOnScreenAdjusted, AngleUnitTrace, DisplayOcrRead, ScenarioStep).
    """
    from neuro.cognition.handlers import HANDLERS, calculator_plan
    from neuro.cognition.runner import run_plan

    return await run_plan(
        ctx, calculator_plan(angle), HANDLERS,
        eyes=eyes, display_reader=display_reader, resume_index=resume_index,
        memory=memory, emotion_engine=emotion_engine,
        thoughts_path=thoughts_path)


if __name__ == "__main__":
    raise SystemExit("scenario module; run via python -m neuro")
