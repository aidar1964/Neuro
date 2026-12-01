"""neuro.body.viewer — наблюдение «глаза Нейро» (Phase 3).

Прибор НАБЛЮДЕНИЯ, не орган: показывает кадр, который OCR читает
прямо сейчас, с рамками распознанных слов. Два режима:

- ``VisionViewer`` (--vision-live) — отдельное окно сбоку.
- ``VisionOverlay`` (--vision-overlay) — рамки ПРЯМО ПОВЕРХ окна
  приложения, только для человека. ЖЁСТКИЙ ГЕЙТ: оверлей включается,
  только если Windows исключил его из захватов экрана
  (SetWindowDisplayAffinity WDA_EXCLUDEFROMCAPTURE, Win10 2004+;
  снимки Нейро — mss/BitBlt-регионы, они такой оверлей не содержат).
  Без исключения рамки попали бы в собственное зрение Нейро —
  оверлей запрещён и молча отключается.

Инъекция как у всех органов: создаётся в CLI, прокидывается в
run_plan → HandlerContext → обработчики. Без флага viewer не
существует и прогоны не меняются совсем. Любой сбой tkinter/PIL
переводит viewer в disabled: Нейро продолжает работать. Отрисовка
целиком в потоке-демоне; show() из чужих потоков только подменяет
последний кадр под замком.
"""
from __future__ import annotations

import ctypes
import threading
from dataclasses import dataclass
from typing import Any

MAX_VIEW_WIDTH = 960
POLL_MS = 80  # ~12 обновлений/с — на каждый проход OCR гарантированно

_GRAY = "#808080"
_GREEN = "#00a651"
_RED = "#e01b24"
_BG = "#111111"
_MAGIC_BG = "#010203"  # прозрачный цвет оверлея (никогда не встречается в UI)

_WDA_EXCLUDEFROMCAPTURE = 0x00000011
_GWL_EXSTYLE = -20
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000


def _bbox_tuple(box: Any) -> tuple[int, int, int, int]:
    """bbox бывает и кортежем, и Rect (зависит от источника слов)."""
    if hasattr(box, "x0"):
        return int(box.x0), int(box.y0), int(box.x1), int(box.y1)
    return int(box[0]), int(box[1]), int(box[2]), int(box[3])


def _toplevel_hwnd(root: Any) -> int:
    """HWND tk-корня: winfo_id отдаёт дочернее окно, родитель — тoplevel."""
    user32 = ctypes.windll.user32
    hwnd = user32.GetParent(root.winfo_id())
    return int(hwnd) if hwnd else int(root.winfo_id())


def _make_click_through(hwnd: int) -> None:
    """Оверлей не получает клики, фокус и кнопку в панели задач:
    мышь остаётся у человека и у Нейро, окно наблюдения невидимо для
    ввода."""
    user32 = ctypes.windll.user32
    style = user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
    user32.SetWindowLongW(
        hwnd, _GWL_EXSTYLE,
        style | _WS_EX_TRANSPARENT | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE)


def _exclude_from_capture(hwnd: int) -> bool:
    """True, только если Windows ИСКЛЮЧИЛ окно из захватов экрана
    (Win10 2004+). Это гейт безопасности оверлея: без исключения
    рамки попадали бы в снимки Нейро."""
    try:
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(
            hwnd, _WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        return False


@dataclass
class VisionFrame:
    """Кадр OCR и всё, что нужно обеим отрисовкам.

    image — ровно то изображение, которое ушло в OCR (обычное,
    бинаризованное, инвертированное, плотный кроп). words — В ЕГО
    координатах; для оверлея они переводятся на экран как
    screen = screen_rect.topleft + (bbox + offset) / scale.
    """

    image: Any                      # PIL.Image (RGB/Gray)
    words: list[dict]               # [{"text": str, "bbox": ...}]
    header: str = ""                # подпись (шаг + цель)
    chosen_text: str | None = None  # слово, выбранное для клика
    click_point_image: tuple[int, int] | None = None  # в координатах image
    click_point_screen: tuple[int, int] | None = None  # экранные
    pass_name: str = ""             # имя прохода OCR (inkotsu@2.0, ...)
    scale: float = 1.0              # image крупнее окна приложения в ...
    offset: tuple[int, int] = (0, 0)  # сдвиг кропа в масштабированном кадре
    screen_rect: tuple[int, int, int, int] | None = None  # окно на экране


class _FrameStore:
    """Общая механика: последний кадр, ленивый поток, graceful-отказ.

    show() потокобезопасен («последний выигрывает»); окно стартует
    лениво на первом кадре или сразу через open_now() — до старта
    сценария, чтобы выскочившее посреди прогона окно не крало фокус.
    autostart=False — только хранить кадры (тесты).
    """

    def __init__(self, title: str = "Neuro eyes",
                 autostart: bool = True) -> None:
        self._title = title
        self._autostart = autostart
        self._lock = threading.Lock()
        self._frame: VisionFrame | None = None
        self._disabled = False
        self._started = False
        self._ready = threading.Event()

    def show(self, frame: VisionFrame) -> None:
        if self._disabled:
            return
        with self._lock:
            self._frame = frame
        if not self._started and self._autostart:
            self._launch()

    def open_now(self, timeout_s: float = 15.0) -> bool:
        """Открыть окно ДО начала работы и дождаться его отрисовки.

        Окно, выскочившее посреди прогона, крадёт фокус: нажатия
        клавиш уходят в наблюдение вместо адресной строки браузера.
        False — окно не открылось/упало/не поддерживается.
        """
        if self._disabled:
            return False
        self._launch()
        if self._ready.wait(timeout_s) and not self._disabled:
            return True
        self._disable()
        return False

    def latest(self) -> VisionFrame | None:
        """Последний кадр без удаления (наблюдение/тесты)."""
        with self._lock:
            return self._frame

    def close(self) -> None:
        """Выключить наблюдение: кадры стираются, окно перестаёт
        обновляться (поток-демон умирает вместе с процессом)."""
        self._disable()

    def _launch(self) -> None:
        if self._started or self._disabled:
            return
        self._started = True
        try:
            threading.Thread(
                target=self._run_tk, daemon=True, name="vision-viewer"
            ).start()
        except Exception:
            self._disable()

    def _disable(self) -> None:
        self._disabled = True
        with self._lock:
            self._frame = None

    def _run_tk(self) -> None:
        raise NotImplementedError


class VisionViewer(_FrameStore):
    """Боковое окно (--vision-live): кадр целиком, рамки на кадре."""

    def _run_tk(self) -> None:
        try:
            import tkinter as tk

            from PIL import Image, ImageTk

            root = tk.Tk()
            root.title(self._title)
            # Не topmost: окно наблюдения не должно само навязываться
            # в поле зрения Нейро (см. докстринг модуля).
            root.resizable(False, False)
            root.configure(bg=_BG)
            canvas = tk.Canvas(root, width=MAX_VIEW_WIDTH, height=200,
                               bg=_BG, highlightthickness=0)
            canvas.pack(fill="both", expand=True)
            canvas.create_text(
                6, 6, anchor="nw", fill="#9aa0a6", font=("Consolas", 9),
                text="жду кадры — поставь окно сбоку, не поверх приложения")
            state: dict[str, Any] = {"photo": None}
            # Окно должно НАРИСОВАТЬСЯ до старта сценария: update
            # выталкивает кадр на экран, и только потом CLI пускает
            # Нейро (open_now ждёт этот момент).
            root.update()
            self._ready.set()

            def poll() -> None:
                try:
                    if not root.winfo_exists():
                        return
                    with self._lock:
                        frame = self._frame
                        self._frame = None
                    if frame is not None:
                        self._draw_frame(canvas, frame, state,
                                         Image, ImageTk)
                    root.after(POLL_MS, poll)
                except Exception:
                    self._disable()
                    try:
                        root.destroy()
                    except Exception:
                        pass

            root.after(POLL_MS, poll)
            root.mainloop()
            self._disable()
        except Exception:
            self._disable()

    def _draw_frame(self, canvas, frame: VisionFrame, state: dict,
                    Image, ImageTk) -> None:
        image = frame.image
        if image.mode != "RGB":
            image = image.convert("RGB")
        k = min(1.0, MAX_VIEW_WIDTH / max(1, image.width))
        if k < 1.0:
            image = image.resize(
                (max(1, int(image.width * k)),
                 max(1, int(image.height * k))))
        photo = ImageTk.PhotoImage(image)
        state["photo"] = photo  # держим ссылку: иначе tk удаляет картинку

        header_h = 34
        canvas.config(width=max(1, image.width),
                      height=min(1200, image.height + header_h))
        canvas.delete("all")
        canvas.create_image(0, header_h, anchor="nw", image=photo)
        canvas.create_text(
            6, 6, anchor="nw", text=frame.header[:160],
            fill="#ffffff", font=("Consolas", 9))
        if frame.pass_name:
            canvas.create_text(
                image.width - 6, 6, anchor="ne",
                text=frame.pass_name[:60], fill="#9aa0a6",
                font=("Consolas", 9))

        chosen_norm = (frame.chosen_text or "").strip().casefold()
        for word in frame.words:
            x0, y0, x1, y1 = _bbox_tuple(word["bbox"])
            x0, y0, x1, y1 = (x0 * k, y0 * k + header_h,
                              x1 * k, y1 * k + header_h)
            is_chosen = (chosen_norm
                         and word["text"].strip().casefold() == chosen_norm)
            if is_chosen:
                canvas.create_rectangle(
                    x0 - 1, y0 - 1, x1 + 1, y1 + 1,
                    outline=_GREEN, width=3)
            else:
                canvas.create_rectangle(
                    x0, y0, x1, y1, outline=_GRAY, width=1)
        if frame.click_point_image is not None:
            cx, cy = frame.click_point_image
            canvas.create_oval(
                cx * k - 4, cy * k + header_h - 4,
                cx * k + 4, cy * k + header_h + 4,
                outline=_RED, width=2)


class VisionOverlay(_FrameStore):
    """Оверлей поверх окна приложения (--vision-overlay), только для
    человека: рамки рисуются в экранных координатах ровно на реальных
    надписях. Окно сквозное для мыши (click-through), без панели
    задач, и исключено из захватов экрана — Нейро его не видит."""

    def _run_tk(self) -> None:
        try:
            import tkinter as tk

            root = tk.Tk()
            root.overrideredirect(True)
            root.attributes("-topmost", True)  # рисовать ПОВЕРХ приложения
            root.configure(bg=_MAGIC_BG)
            root.attributes("-transparentcolor", _MAGIC_BG)
            canvas = tk.Canvas(root, width=1, height=1,
                               bg=_MAGIC_BG, highlightthickness=0)
            canvas.pack(fill="both", expand=True)
            hwnd = _toplevel_hwnd(root)
            _make_click_through(hwnd)
            if not _exclude_from_capture(hwnd):
                # ГЕЙТ: без исключения из захватов оверлей попал бы в
                # собственные снимки Нейро — включать его запрещено.
                self._disable()
                root.destroy()
                return
            canvas.create_text(
                6, 4, anchor="nw", fill=_GREEN, font=("Consolas", 9),
                text="жду кадры (невидимо для Нейро)")
            # Окно должно НАРИСОВАТЬСЯ до старта сценария (open_now).
            root.update()
            self._ready.set()

            def poll() -> None:
                try:
                    if not root.winfo_exists():
                        return
                    with self._lock:
                        frame = self._frame
                        self._frame = None
                    if frame is not None:
                        self._draw_overlay(canvas, root, frame)
                    root.after(POLL_MS, poll)
                except Exception:
                    self._disable()
                    try:
                        root.destroy()
                    except Exception:
                        pass

            root.after(POLL_MS, poll)
            root.mainloop()
            self._disable()
        except Exception:
            self._disable()

    def _draw_overlay(self, canvas, root, frame: VisionFrame) -> None:
        rect = frame.screen_rect
        if rect is None:
            return
        rx0, ry0, rx1, ry1 = rect
        width, height = max(1, rx1 - rx0), max(1, ry1 - ry0)
        root.geometry(f"{width}x{height}+{rx0}+{ry0}")
        canvas.config(width=width, height=height)
        canvas.delete("all")
        scale = max(0.01, float(frame.scale))
        off_x, off_y = frame.offset
        chosen_norm = (frame.chosen_text or "").strip().casefold()
        for word in frame.words:
            wx0, wy0, wx1, wy1 = _bbox_tuple(word["bbox"])
            x0 = (wx0 + off_x) / scale
            y0 = (wy0 + off_y) / scale
            x1 = (wx1 + off_x) / scale
            y1 = (wy1 + off_y) / scale
            if chosen_norm and word["text"].strip().casefold() == chosen_norm:
                canvas.create_rectangle(
                    x0 - 1, y0 - 1, x1 + 1, y1 + 1, outline=_GREEN, width=3)
            else:
                canvas.create_rectangle(
                    x0, y0, x1, y1, outline=_GRAY, width=1)
        if frame.click_point_screen is not None:
            cx, cy = frame.click_point_screen
            canvas.create_oval(
                cx - rx0 - 4, cy - ry0 - 4, cx - rx0 + 4, cy - ry0 + 4,
                outline=_RED, width=2)
        canvas.create_text(
            6, 4, anchor="nw", text=frame.header[:120],
            fill=_GREEN, font=("Consolas", 9))
