"""Диагностика согласованности координат UIA ↔ Win32 ↔ курсор.

Главный подозреваемый всех «кликов мимо»: DPI-виртуализация. Если
процесс не заявил per-monitor awareness ДО первых координатных
вызовов, Windows отдаёт ему координаты в виртуальных единицах
(масштаб ≠100%), а UIA — физические. Итог: всё, что считает сценарий,
уезжает на клик мимо цели.

Запуск при ОТКРЫТОМ калькуляторе:
    python tools\probe_dpi.py
Мышь не трогать 2 секунды после запуска.
"""
import ctypes
import time

import win32api
import win32gui


def main() -> None:
    # 1. Заявляем awareness так же, как это делает __main__.
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception as exc:
        print("SetProcessDpiAwareness(2):", exc)
    ctx = ctypes.windll.user32.GetThreadDpiAwarenessContext()
    aw = ctypes.windll.user32.GetAwarenessFromDpiAwarenessContext(ctx)
    print(f"DPI awareness: {aw}  (2 = per-monitor — норма; 0/1 = виртуализация)")

    # 2. Совпадают ли Win32 и UIA в координатах одного окна?
    hwnd = win32gui.FindWindow(None, "Калькулятор")
    if not hwnd:
        print("Открой калькулятор и повтори.")
        return
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    print(f"Win32 GetWindowRect:  ({l},{t})-({r},{b})")

    from neuro.body.uia_locator import _engine
    uia, mod = _engine()
    ur = uia.ElementFromHandle(hwnd).CurrentBoundingRectangle
    print(f"UIA BoundingRect:     ({ur.left},{ur.top})-({ur.right},{ur.bottom})")
    if (l, t, r, b) == (ur.left, ur.top, ur.right, ur.bottom):
        print("=> Win32 и UIA СОВПАДАЮТ: виртуализации нет.")
    else:
        print("=> РАСХОЖДЕНИЕ! DPI-виртуализация подтверждена — клики уезжают.")

    # 3. Точность постановки курсора (проверка SetCursorPos/GetCursorPos).
    cx, cy = (l + r) // 2, (t + b) // 2
    print(f"Ставлю курсор в ({cx},{cy})... не двигай мышь!")
    win32api.SetCursorPos((cx, cy))
    time.sleep(0.5)
    gx, gy = win32api.GetCursorPos()
    ok = (gx, gy) == (cx, cy)
    print(f"GetCursorPos: ({gx},{gy}) — " + ("точно" if ok else "СЪЕХАЛО"))

    # 4. Что Windows считает находящимся под курсором?
    under = win32gui.WindowFromPoint((gx, gy))
    print(f"Окно под курсором: {win32gui.GetWindowText(under)!r}")


if __name__ == "__main__":
    main()