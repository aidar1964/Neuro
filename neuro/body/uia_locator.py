"""neuro.body.uia_locator — UIA-реализация TargetFinder.

COM-гигиена:
- движок thread-local (asyncio.to_thread → пул потоков);
- TTL движка 3 c: протухший STA-контекст отдаёт устаревшие данные
  без ошибок — пересоздание дешевле диагностики;
- самоотлечение при исключениях.

Стратегия scoped-поиска (find_in_foreground) — точная копия пути
tools/dump_calculator.py, доказавшего работу на этой машине:
    root → FindAll(Children, TrueCondition) → выбор узлов
    (совпадение HWND, затем совпадение PID — попапы приложения)
    → полный обход FindAll(TrueCondition) + фильтр в Python.
PropertyCondition-поиск (FindFirst) на UWP-дереве калькулятора
ненадёжен: быстрые пустые результаты при живом дереве. Ошибки
не глотаются: копятся в _last_fg_error и видны в debug_state.
"""
from __future__ import annotations

import threading
import time

from neuro.body.locator import Rect, Target

_tls = threading.local()


def _engine():
    cached = getattr(_tls, "engine", None)
    if cached is not None:
        return cached
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()  # COM для ЭТОГО потока пула
    mod = comtypes.client.GetModule("UIAutomationCore.dll")
    uia = comtypes.client.CreateObject(
        mod.CUIAutomation, interface=mod.IUIAutomation)
    cached = (uia, mod)
    _tls.engine = cached
    return cached


def _drop_engine() -> None:
    _tls.engine = None


def _find_element(target: Target):
    """Глобальный поиск с самоотлечением (утилиты, совместимость)."""
    for attempt in (1, 2):
        element, error = _search_everywhere(target)
        if element is not None:
            return element
        if attempt == 1 and error:
            _drop_engine()
    return None


def _search_everywhere(target: Target):
    try:
        uia, mod = _engine()
        root = uia.GetRootElement()
    except Exception as exc:
        return None, f"engine: {exc}"

    candidates = []
    try:
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        if hwnd:
            candidates.append(uia.ElementFromHandle(int(hwnd)))
    except Exception:
        pass
    try:
        arr = root.FindAll(mod.TreeScope_Children, uia.CreateTrueCondition())
        for i in range(arr.Length):
            try:
                candidates.append(arr.GetElement(i))
            except Exception:
                continue
    except Exception as exc:
        if not candidates:
            return None, f"enumerate: {exc}"

    err = ""
    for scope in candidates:
        el, e = _walk_find(scope, target)
        if el is not None:
            return el, ""
        if e:
            err = e
    return None, err


def _walk_find(scope, target: Target):
    """Полный обход поддерева с фильтром в Python. Единственный
    способ поиска, доказанно работающий с UWP-деревом калькулятора."""
    try:
        uia, mod = _engine()
        arr = scope.FindAll(mod.TreeScope_Descendants,
                            uia.CreateTrueCondition())
    except Exception as exc:
        return None, f"walk: {exc}"
    for i in range(arr.Length):
        try:
            el = arr.GetElement(i)
        except Exception:
            continue
        try:
            aid = el.CurrentAutomationId or ""
            name = el.CurrentName or ""
        except Exception:
            continue
        if target.automation_id and aid == target.automation_id:
            return el, ""
        for n in target.names:
            if n and name == n:
                return el, ""
    return None, ""


class UiaTargetFinder:
    """Синхронный. Сценарий вызывает через asyncio.to_thread."""

    is_live = True
    ENGINE_TTL_S = 3.0

    def _engine_fresh(self):
        now = time.monotonic()
        if now - getattr(_tls, "engine_ts", 0.0) > self.ENGINE_TTL_S:
            _drop_engine()
            _tls.engine_ts = now
        return _engine()

    # ─── Глобальный поиск (утилиты, совместимость) ───

    def find(self, target: Target) -> Rect | None:
        try:
            elem = _find_element(target)
            if elem is None:
                return None
            r = elem.CurrentBoundingRectangle
            if r.right <= r.left or r.bottom <= r.top:
                return None
            return Rect(int(r.left), int(r.top),
                        int(r.right), int(r.bottom))
        except Exception:
            return None

    def read_text(self, target: Target) -> str | None:
        try:
            elem = _find_element(target)
            if elem is None:
                return None
            value = self._value(elem)
            if value:
                return value
            return elem.CurrentName or None
        except Exception:
            return None

    # ─── Scoped-поиск: путь dump-скрипта (сценарии) ───

    def _fg_scopes(self, uia, mod) -> tuple[list, str]:
        """Узлы для поиска: foreground-HWND первым, затем попапы
        того же процесса (PID-match — зомби-безопасно)."""
        import win32gui
        import win32process

        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return [], "no foreground window"
        try:
            _, fg_pid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception as exc:
            return [], f"pid: {exc}"

        root = uia.GetRootElement()
        try:
            arr = root.FindAll(mod.TreeScope_Children,
                               uia.CreateTrueCondition())
        except Exception as exc:
            return [], f"root-children: {exc}"

        scopes: list = []
        errors: list[str] = []
        for i in range(arr.Length):
            try:
                el = arr.GetElement(i)
            except Exception:
                continue
            node_hwnd = 0
            try:
                node_hwnd = int(el.CurrentNativeWindowHandle or 0)
            except Exception:
                pass
            if node_hwnd == int(hwnd):
                scopes.insert(0, el)  # точное окно — первым
                continue
            if node_hwnd:
                try:
                    _, pid = win32process.GetWindowThreadProcessId(node_hwnd)
                    if pid and pid == fg_pid:
                        scopes.append(el)  # попапы того же процесса
                except Exception:
                    pass
        if not scopes:
            errors.append(f"no scope for hwnd={hwnd} pid={fg_pid}")
        return scopes, "; ".join(errors)

    def _scoped_locate(self, target: Target):
        """(элемент | None, текст_ошибок). Без глотания вслепую."""
        try:
            uia, mod = self._engine_fresh()
        except Exception as exc:
            return None, f"engine: {exc}"
        scopes, err = self._fg_scopes(uia, mod)
        if not scopes:
            return None, err
        errors: list[str] = []
        for scope in scopes:
            el, e = _walk_find(scope, target)
            if el is not None:
                return el, ""
            if e:
                errors.append(e)
        return None, "; ".join(errors) if errors else err

    @staticmethod
    def _rect_of(el) -> Rect | None:
        try:
            r = el.CurrentBoundingRectangle
        except Exception:
            return None
        if r.right <= r.left or r.bottom <= r.top:
            return None
        return Rect(int(r.left), int(r.top),
                    int(r.right), int(r.bottom))

    def find_in_foreground(self, target: Target) -> Rect | None:
        el, err = self._scoped_locate(target)
        self._last_fg_error = err
        if el is None:
            return None
        return self._rect_of(el)

    def read_text_in_foreground(self, target: Target) -> str | None:
        el, err = self._scoped_locate(target)
        self._last_fg_error = err
        if el is None:
            return None
        value = self._value(el)
        if value:
            return value
        try:
            return el.CurrentName or None
        except Exception:
            return None

    def read_toggle_in_foreground(self, target: Target) -> bool | None:
        """ToggleState элемента в foreground-окне (True=On). None =
        не найдено / паттерна нет — гвардии обязаны молчать."""
        try:
            uia, mod = self._engine_fresh()
            import win32gui
            hwnd = win32gui.GetForegroundWindow()
            if not hwnd:
                return None
            scope = uia.ElementFromHandle(int(hwnd))
            el, _ = _walk_find(scope, target)
            if el is None:
                return None
            raw = el.GetCurrentPattern(mod.UIA_TogglePatternId)
            if raw is None:
                return None
            state = int(raw.QueryInterface(
                mod.IUIAutomationTogglePattern).CurrentToggleState)
            return state == 1
        except Exception:
            return None

    def debug_state(self) -> str:
        """Чёрный ящик: фокус, окна, последняя ошибка scoped-поиска."""
        parts = []
        try:
            import win32gui
            hwnd = win32gui.GetForegroundWindow()
            parts.append(f"foreground={win32gui.GetWindowText(hwnd)!r}")
        except Exception as exc:
            parts.append(f"foreground_failed: {exc}")
        try:
            uia, mod = self._engine_fresh()
            root = uia.GetRootElement()
            arr = root.FindAll(mod.TreeScope_Children,
                               uia.CreateTrueCondition())
            names = []
            for i in range(arr.Length):
                try:
                    el = arr.GetElement(i)
                    nm = el.CurrentName or el.CurrentClassName or "?"
                    names.append(nm[:30])
                except Exception:
                    continue
            parts.append(f"windows({len(names)})={names}")
        except Exception as exc:
            parts.append(f"enum_failed: {exc}")
        last_err = getattr(self, "_last_fg_error", "")
        if last_err:
            parts.append(f"last_fg_error={last_err[:120]}")
        return "; ".join(parts)

    @staticmethod
    def _value(elem) -> str | None:
        try:
            _, mod = _engine()
            raw = elem.GetCurrentPattern(mod.UIA_ValuePatternId)
            if raw is None:
                return None
            return (raw.QueryInterface(mod.IUIAutomationValuePattern)
                    .CurrentValue or None)
        except Exception:
            return None