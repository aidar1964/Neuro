"""neuro.scenarios.browser_probe — локальная страница для браузерной
задачи планера (Phase 3, проверка общности).

Страница детерминированная и офлайновая: текст для OCR известен
заранее, сеть не нужна. Так браузерная задача проверяет именно
планер (запуск приложения, фокус адресной строки, посимвольный ввод
URL со спецсимволами, ожидание загрузки, OCR-проверку), а не
доступность интернета.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

PROBE_TEXT = "Neuro browser probe 4711"
PROBE_WORDS = tuple(PROBE_TEXT.split())

# Action-страница: кнопку надо найти глазами (OCR) и нажать; результат
# появляется ТОЛЬКО после клика — это проверяет поиск элементов в
# браузере, где UIA в Chromium почти пуст.
ACTION_TEXT = "Neuro action probe 4711"
# Уникальная метка: общие слова («Click») находятся и в чужом тексте —
# живой кейс 2026-11-21 дал ложное попадание в чат VS Code.
ACTION_BUTTON = "Activate"
ACTION_RESULT = "Result 90210"

_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>Neuro probe</title>
</head>
<body style="margin:0;font-family:Segoe UI,Arial,sans-serif;
             background:#ffffff;color:#111111">
<h1 style="font-size:48px;margin:48px 0 0 48px">{text}</h1>
<p style="font-size:28px;margin:24px 0 0 48px">planner generality check</p>
</body>
</html>
"""

_ACTION_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>Neuro action probe</title>
</head>
<body style="margin:0;font-family:Segoe UI,Arial,sans-serif;
             background:#ffffff;color:#111111">
<h1 style="font-size:44px;margin:40px 0 0 48px">{text}</h1>
<button id="go" style="font-size:40px;padding:20px 44px;
        margin:40px 0 0 48px;border:4px solid #1a5fb4;border-radius:10px;
        background:#dbe9ff;color:#111111">{button}</button>
<p id="out" style="display:none;font-size:44px;margin:40px 0 0 48px;
        color:#0b6b2f">{result}</p>
<script>
document.getElementById('go').addEventListener('click', function () {{
  document.getElementById('out').style.display = 'block';
}});
</script>
</body>
</html>
"""


def write_probe_page(directory: Path, text: str = PROBE_TEXT,
                     name: str = "index.html") -> Path:
    """Записать probe-страницу и вернуть путь к файлу.

    Текст экранируется: --expect-text со спецсимволами HTML (`<`, `&`)
    не должен ломать разметку страницы.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(_TEMPLATE.format(text=html.escape(text)),
                    encoding="utf-8")
    return path


def write_action_page(directory: Path, text: str = ACTION_TEXT,
                      button: str = ACTION_BUTTON,
                      result: str = ACTION_RESULT,
                      name: str = "action.html") -> Path:
    """Action-страница: заголовок, кнопка и скрытый результат.

    Результат проявляется только после клика по кнопке — так OCR-
    проверка текста доказывает, что клик действительно случился.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        _ACTION_TEMPLATE.format(text=html.escape(text),
                                button=html.escape(button),
                                result=html.escape(result)),
        encoding="utf-8")
    return path


# Приманки: похожие надписи рядом с целью. Клик по любой из них — уже
# ложное срабатывание, поэтому страница показывает РАЗНЫЕ результаты:
# правильная цель даёт DECOY_RESULT, приманка — DECOY_WRONG_RESULT.
DECOY_TEXT = "Neuro decoy probe 4711"
DECOY_TARGET = "Activate"
DECOY_LABELS = ("Deactivate", "Reactivate", "Activate later")
DECOY_RESULT = "Result 90210"
DECOY_WRONG_RESULT = "Wrong button 40404"

_DECOY_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>Neuro decoy probe</title>
</head>
<body style="margin:0;font-family:Segoe UI,Arial,sans-serif;
             background:#ffffff;color:#111111">
<h1 style="font-size:44px;margin:40px 0 0 48px">{text}</h1>
{buttons}
<p id="out" style="display:none;font-size:44px;margin:40px 0 0 48px;
        color:#0b6b2f">{result}</p>
<p id="wrong" style="display:none;font-size:44px;margin:20px 0 0 48px;
        color:#a51d2d">{wrong}</p>
<script>
document.getElementById('target').addEventListener('click', function () {{
  document.getElementById('out').style.display = 'block';
}});
document.querySelectorAll('.decoy').forEach(function (node) {{
  node.addEventListener('click', function () {{
    document.getElementById('wrong').style.display = 'block';
  }});
}});
</script>
</body>
</html>
"""


def write_decoy_page(directory: Path, text: str = DECOY_TEXT,
                     target: str = DECOY_TARGET,
                     decoys: tuple[str, ...] = DECOY_LABELS,
                     result: str = DECOY_RESULT,
                     wrong: str = DECOY_WRONG_RESULT,
                     include_target: bool = True,
                     name: str = "decoy.html") -> Path:
    """Страница с приманками: рядом с целью стоят похожие надписи.

    `include_target=False` даёт страницу, где правильный ответ — «не
    найдено»: кликать НЕЛЬЗЯ, любая приманка покажет Wrong button.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    style = ("font-size:40px;padding:18px 36px;margin:24px 0 0 48px;"
             "border:4px solid #1a5fb4;border-radius:10px;"
             "background:#dbe9ff;color:#111111;display:block")
    buttons = []
    if include_target:
        buttons.append(
            f'<button id="target" style="{style}">'
            f'{html.escape(target)}</button>')
    for index, label in enumerate(decoys):
        buttons.append(
            f'<button class="decoy" id="decoy{index}" style="{style}">'
            f'{html.escape(label)}</button>')
    path = directory / name
    path.write_text(
        _DECOY_TEMPLATE.format(text=html.escape(text),
                               buttons="\n".join(buttons),
                               result=html.escape(result),
                               wrong=html.escape(wrong)),
        encoding="utf-8")
    return path


# Перемещающаяся кнопка: после каждого клика она исчезает и появляется
# в НОВОЙ точке — цель приходится искать заново по всей странице.
MOVING_TEXT = "Neuro moving target 4711"
MOVING_BUTTON = "Activate"
MOVING_RESULT = "Result 90210"
MOVING_ROUNDS = 5
MOVING_FONT_PX = 36
MOVING_SCALE = 1.0

# Пресеты цвета кнопки. Цвет фона не важен сам по себе — OCR видит
# ЯРКОСТЬ; текст подбирается контрастным автоматически.
COLOR_PRESETS = {
    "default": "#dbe9ff",
    "blue": "#1a5fb4",
    "red": "#c01c28",
    "green": "#26a269",
    "yellow": "#f5c211",
    "white": "#ffffff",
    "gray": "#bbbbbb",
    "black": "#111111",
}


def luminance(hex_color: str) -> float:
    """Относительная яркость 0..255 (Rec. 601) — то, что реально видит
    OCR; оттенок сам по себе не влияет."""
    value = hex_color.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if len(value) != 6:
        raise ValueError(f"not a hex color: {hex_color!r}")
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return 0.299 * r + 0.587 * g + 0.114 * b


def text_color_for(background: str, threshold: float = 140.0) -> str:
    """Контрастный цвет текста для фона: тёмный текст на светлом и
    наоборот. Без этого «цветной» эксперимент мерил бы не то."""
    return "#111111" if luminance(background) >= threshold else "#ffffff"


def resolve_color(value: str | None) -> str | None:
    """Имя пресета или #RRGGBB -> hex. None — цвет по умолчанию."""
    if value is None:
        return None
    key = value.strip().lower()
    if key in COLOR_PRESETS:
        return COLOR_PRESETS[key]
    if key.startswith("#"):
        luminance(key)  # валидация формата
        return key
    raise ValueError(
        f"unknown color {value!r}; use a preset ({', '.join(COLOR_PRESETS)}) "
        f"or #RRGGBB")
# Стартовая точка отличается от всех последующих: первый клик обязан
# СДВИНУТЬ кнопку, иначе экран не меняется и верификатор повторяет клик,
# прокручивая счётчик страницы дважды (живой кейс 2026-11-21).
MOVING_START = (60, 360)
# По одной точке на клик, кроме последнего (последний показывает результат).
MOVING_POSITIONS = (
    (1450, 150), (280, 700), (1520, 660), (820, 430),
)

_MOVING_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>Neuro moving probe</title>
</head>
<body style="margin:0;font-family:Segoe UI,Arial,sans-serif;
             background:#ffffff;color:#111111">
<h1 style="font-size:40px;margin:32px 0 0 48px">{text}</h1>
<button id="go" style="position:absolute;left:{x0}px;top:{y0}px;
        font-size:{font}px;padding:{pad}px {padx}px;border:{border}px solid {border_color};
        border-radius:{radius}px;background:{bg};color:{fg}">{button}</button>
<p id="out" style="display:none;font-size:44px;margin:40px 0 0 48px;
        color:#0b6b2f">{result}</p>
<script>
const moves = {moves};
let next = 0;
const button = document.getElementById('go');
button.addEventListener('click', function () {{
  if (next < moves.length) {{
    const move = moves[next];
    next += 1;
    button.style.left = move[0] + 'px';
    button.style.top = move[1] + 'px';
    return;
  }}
  button.style.display = 'none';
  document.getElementById('out').style.display = 'block';
}});
</script>
</body>
</html>
"""


def write_moving_page(directory: Path, text: str = MOVING_TEXT,
                      button: str = MOVING_BUTTON,
                      result: str = MOVING_RESULT,
                      rounds: int = MOVING_ROUNDS,
                      scale: float = MOVING_SCALE,
                      background: str | None = None,
                      text_color: str | None = None,
                      name: str = "moving.html") -> Path:
    """Страница с перемещающейся кнопкой: каждый клик переносит цель в
    новую точку, последний (rounds-й) показывает результат.

    Точек ровно `rounds - 1`: каждое перемещение обязано менять экран,
    иначе повтор клика сдвинет счётчик дважды.

    scale масштабирует шрифт, отступы и рамку; background — цвет кнопки
    (пресет уже разрешён в hex), text_color — цвет текста (по умолчанию
    автоматически контрастный).
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    positions = MOVING_POSITIONS[: max(1, int(rounds) - 1)]
    x0, y0 = MOVING_START
    scale = max(0.1, float(scale))
    bg = background or COLOR_PRESETS["default"]
    fg = text_color or text_color_for(bg)
    path.write_text(
        _MOVING_TEMPLATE.format(
            text=html.escape(text),
            button=html.escape(button),
            result=html.escape(result),
            x0=x0, y0=y0,
            moves=json.dumps([list(p) for p in positions]),
            font=max(6, round(MOVING_FONT_PX * scale)),
            pad=max(1, round(18 * scale)),
            padx=max(2, round(40 * scale)),
            border=max(1, round(4 * scale)),
            border_color=fg,
            radius=max(2, round(10 * scale)),
            bg=bg,
            fg=fg,
        ),
        encoding="utf-8")
    return path


# Форма: клик по метке поля (checkbox `Name` ставит фокус в input),
# набор значения и Submit. Результат содержит набранное значение и
# появляется только после клика — OCR-проверка доказывает и ввод,
# и действие. Значение не зашито в HTML: его набирает план.
FORM_TEXT = "Neuro form probe 4711"
FORM_FIELD = "Name"
FORM_VALUE = "Neuro"
FORM_BUTTON = "Submit"
FORM_RESULT_PREFIX = "Hello"
FORM_RESULT_SUFFIX = "4711"
FORM_RESULT = f"{FORM_RESULT_PREFIX} {FORM_VALUE} {FORM_RESULT_SUFFIX}"

_FORM_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>Neuro form probe</title>
</head>
<body style="margin:0;font-family:Segoe UI,Arial,sans-serif;
             background:#ffffff;color:#111111">
<h1 style="font-size:44px;margin:40px 0 0 48px">{text}</h1>
<label style="display:block;font-size:34px;margin:36px 0 0 48px">
<input id="edit" type="checkbox"
       style="width:32px;height:32px;vertical-align:middle"> {field}</label>
<input id="name" type="text" autocomplete="off" spellcheck="false"
       style="display:block;font-size:36px;padding:12px 16px;
              margin:16px 0 0 48px;width:520px;
              border:4px solid #1a5fb4;border-radius:10px">
<button id="go" type="button" style="font-size:40px;padding:18px 44px;
        margin:28px 0 0 48px;border:4px solid #1a5fb4;border-radius:10px;
        background:#dbe9ff;color:#111111">{button}</button>
<p id="out" style="display:none;font-size:44px;margin:36px 0 0 48px;
        color:#0b6b2f"></p>
<script>
document.getElementById('edit').addEventListener('change', function () {{
  document.getElementById('name').focus();
}});
document.getElementById('go').addEventListener('click', function () {{
  const value = document.getElementById('name').value.trim() || 'nobody';
  const out = document.getElementById('out');
  out.textContent = {prefix_js} + ' ' + value + ' ' + {suffix_js};
  out.style.display = 'block';
}});
</script>
</body>
</html>
"""


def write_form_page(directory: Path, text: str = FORM_TEXT,
                    field: str = FORM_FIELD, button: str = FORM_BUTTON,
                    result_prefix: str = FORM_RESULT_PREFIX,
                    result_suffix: str = FORM_RESULT_SUFFIX,
                    name: str = "form.html") -> Path:
    """Form-страница: метка поля ставит фокус в input, Submit показывает
    результат с набранным значением.

    Чекбокс выбран видимой мишенью для `click_text`: его переключение
    даёт проверяемое изменение экрана, а `change` переносит фокус в
    input. Результат скрыт до клика, поэтому OCR-проверка доказывает
    и ввод, и действие; значение набирает план, а не страница.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        _FORM_TEMPLATE.format(
            text=html.escape(text),
            field=html.escape(field),
            button=html.escape(button),
            prefix_js=json.dumps(result_prefix, ensure_ascii=False),
            suffix_js=json.dumps(result_suffix, ensure_ascii=False),
        ),
        encoding="utf-8")
    return path


# Негативный путь формы: неверное значение показывает ошибку, правильное —
# результат. План проверяет validation, очистку поля и повторный Submit.
FORM_ERROR_TEXT = "Neuro form guard 4711"
# Не "Name": это слово есть в тексте ошибки "Wrong name 40404", и
# click_text мог бы выбрать его вместо метки поля.
FORM_ERROR_FIELD = "Alias"
FORM_ERROR_WRONG = "Nobody"
FORM_ERROR_VALUE = "Neuro"
FORM_ERROR_BUTTON = "Submit"
FORM_ERROR_MESSAGE = "Wrong name 40404"
FORM_ERROR_RESULT = (
    f"{FORM_RESULT_PREFIX} {FORM_ERROR_VALUE} {FORM_RESULT_SUFFIX}")

_FORM_ERROR_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>Neuro form guard</title>
</head>
<body style="margin:0;font-family:Segoe UI,Arial,sans-serif;
             background:#ffffff;color:#111111">
<h1 style="font-size:44px;margin:40px 0 0 48px">{text}</h1>
<label style="display:block;font-size:34px;margin:36px 0 0 48px">
<input id="edit" type="checkbox"
       style="width:32px;height:32px;vertical-align:middle"> {field}</label>
<input id="name" type="text" autocomplete="off" spellcheck="false"
       style="display:block;font-size:36px;padding:12px 16px;
              margin:16px 0 0 48px;width:520px;
              border:4px solid #1a5fb4;border-radius:10px">
<button id="go" type="button" style="font-size:40px;padding:18px 44px;
        margin:28px 0 0 48px;border:4px solid #1a5fb4;border-radius:10px;
        background:#dbe9ff;color:#111111">{button}</button>
<p id="error" style="display:none;font-size:40px;margin:36px 0 0 48px;
        padding:12px 20px;background:#111111;color:#ffffff">{error}</p>
<p id="out" style="display:none;font-size:44px;margin:36px 0 0 48px;
        color:#0b6b2f"></p>
<script>
document.getElementById('edit').addEventListener('change', function () {{
  document.getElementById('name').focus();
}});
document.getElementById('go').addEventListener('click', function () {{
  const value = document.getElementById('name').value.trim();
  const ok = value === {correct_js};
  const error = document.getElementById('error');
  const out = document.getElementById('out');
  error.style.display = ok ? 'none' : 'block';
  out.style.display = ok ? 'block' : 'none';
  out.textContent = ok
    ? ({prefix_js} + ' ' + value + ' ' + {suffix_js})
    : '';
}});
</script>
</body>
</html>
"""


def write_form_error_page(directory: Path, text: str = FORM_ERROR_TEXT,
                          field: str = FORM_ERROR_FIELD,
                          button: str = FORM_ERROR_BUTTON,
                          correct: str = FORM_ERROR_VALUE,
                          error: str = FORM_ERROR_MESSAGE,
                          result_prefix: str = FORM_RESULT_PREFIX,
                          result_suffix: str = FORM_RESULT_SUFFIX,
                          name: str = "form-error.html") -> Path:
    """Form-страница с validation: неверное имя даёт ошибку, верное —
    результат.

    Правильное значение встроено только в JS-сравнение и не выводится
    на странице; неверное значение набирает план. Ошибка и результат
    скрыты до Submit, причём показывается ровно одно из них. Так
    OCR-проверка ошибки и последующего результата доказывает и
    validation, и исправление.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        _FORM_ERROR_TEMPLATE.format(
            text=html.escape(text),
            field=html.escape(field),
            button=html.escape(button),
            error=html.escape(error),
            correct_js=json.dumps(correct, ensure_ascii=False),
            prefix_js=json.dumps(result_prefix, ensure_ascii=False),
            suffix_js=json.dumps(result_suffix, ensure_ascii=False),
        ),
        encoding="utf-8")
    return path


# Модальный оверлей: до клика Accept он ПОКРЫВАЕТ целевую кнопку,
# как cookie-баннер на настоящем сайте. План обязан сначала убрать
# препятствие и только потом искать цель — иначе OCR её не видит.
POPUP_TEXT = "Neuro popup probe 4721"
POPUP_BANNER = "Cookies notice 909"
POPUP_DISMISS = "Accept"
POPUP_TARGET = "Download"
POPUP_RESULT = "Neuro popup 4721"

_POPUP_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>Neuro popup probe</title>
</head>
<body style="margin:0;font-family:Segoe UI,Arial,sans-serif;
             background:#ffffff;color:#111111">
<h1 style="font-size:44px;margin:40px 0 0 48px">{text}</h1>
<button id="go" style="font-size:40px;padding:18px 44px;
        margin:28px 0 0 48px;border:4px solid #1a5fb4;border-radius:10px;
        background:#dbe9ff;color:#111111">{target}</button>
<p id="out" style="display:none;font-size:44px;margin:36px 0 0 48px;
        color:#0b6b2f">{result}</p>
<div id="overlay" style="position:fixed;left:0;top:0;width:100%;height:100%;
        background:#ffffff;z-index:10">
<h2 style="font-size:40px;margin:120px 0 0 48px">{banner}</h2>
<button id="dismiss" style="font-size:40px;padding:18px 44px;
        margin:28px 0 0 48px;border:4px solid #a51d2d;border-radius:10px;
        background:#ffe6e6;color:#111111">{dismiss}</button>
</div>
<script>
document.getElementById('dismiss').addEventListener('click', function () {{
  document.getElementById('overlay').style.display = 'none';
}});
document.getElementById('go').addEventListener('click', function () {{
  document.getElementById('out').style.display = 'block';
}});
</script>
</body>
</html>
"""


def write_popup_page(directory: Path, text: str = POPUP_TEXT,
                     banner: str = POPUP_BANNER,
                     dismiss: str = POPUP_DISMISS,
                     target: str = POPUP_TARGET,
                     result: str = POPUP_RESULT,
                     name: str = "popup.html") -> Path:
    """Страница с модальным оверлеем: баннер закрывает целевую кнопку.

    Полноэкранный слой (#overlay) с баннером и кнопкой Accept лежит
    ПОВЕРХ цели — OCR видит только баннер, пока оверлей не скрыт. Клик
    Accept убирает слой, клик по цели показывает результат. Так план
    тренирует «сначала убери препятствие» — главный сюрприз реального
    веба.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        _POPUP_TEMPLATE.format(
            text=html.escape(text),
            banner=html.escape(banner),
            dismiss=html.escape(dismiss),
            target=html.escape(target),
            result=html.escape(result),
        ),
        encoding="utf-8")
    return path


# Страница «404»: целевой фразы на ней НЕТ вовсе. Финальная OCR-
# проверка обязана честно упасть с диагнозом «какие слова не видны» —
# план заканчивается ScenarioFailed вместо беспорядочных кликов.
MISSING_TEXT = "Error 404"
MISSING_SUB = "Neuro lost page 4722"
# Ни одного слова этой фразы нет на странице: диагноз называет все три
# слова. Живой прогон 2026-11-23 с «...4722» назвал только два — число
# совпало с подписью, и проверка посчитала его увиденным.
MISSING_EXPECTED = "Download ready 4799"

_MISSING_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>Neuro lost page</title>
</head>
<body style="margin:0;font-family:Segoe UI,Arial,sans-serif;
             background:#ffffff;color:#111111">
<h1 style="font-size:64px;margin:80px 0 0 48px">{text}</h1>
<p style="font-size:36px;margin:24px 0 0 48px">{sub}</p>
</body>
</html>
"""


def write_missing_page(directory: Path, text: str = MISSING_TEXT,
                       sub: str = MISSING_SUB,
                       name: str = "missing.html") -> Path:
    """Страница «404»: заголовок и подпись, цели нет.

    `MISSING_EXPECTED` сознательно отсутствует на странице: план, который
    её проверяет, обязан закончить ScenarioFailed с перечнем ненайденных
    слов. Это экзамен на честное поражение, не на поиск.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        _MISSING_TEMPLATE.format(text=html.escape(text),
                                 sub=html.escape(sub)),
        encoding="utf-8")
    return path


# Контент ниже сгиба: кнопка на 1600px ниже заголовка. Без прокрутки
# её не существует для OCR — End прыгает в низ страницы, и только
# потом цель можно найти глазами.
SCROLL_TEXT = "Neuro scroll probe 4723"
SCROLL_TARGET = "Reveal"
SCROLL_RESULT = "Neuro reached bottom 4723"
SCROLL_SPACER_PX = 1600

_SCROLL_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>Neuro scroll probe</title>
</head>
<body style="margin:0;font-family:Segoe UI,Arial,sans-serif;
             background:#ffffff;color:#111111">
<h1 style="font-size:44px;margin:40px 0 0 48px">{text}</h1>
<div style="height:{spacer}px"></div>
<button id="go" style="font-size:40px;padding:18px 44px;
        margin:0 0 120px 48px;border:4px solid #1a5fb4;border-radius:10px;
        background:#dbe9ff;color:#111111">{target}</button>
<p id="out" style="display:none;position:fixed;left:48px;top:24px;
        font-size:44px;color:#0b6b2f;background:#ffffff;
        padding:8px 16px">{result}</p>
<script>
document.getElementById('go').addEventListener('click', function () {{
  document.getElementById('out').style.display = 'block';
}});
</script>
</body>
</html>
"""


def write_scroll_page(directory: Path, text: str = SCROLL_TEXT,
                      target: str = SCROLL_TARGET,
                      result: str = SCROLL_RESULT,
                      spacer_px: int = SCROLL_SPACER_PX,
                      name: str = "scroll.html") -> Path:
    """Страница с контентом ниже сгиба: разделитель-спейсер уводит
    кнопку за пределы первого экрана.

    Результат закреплён (position:fixed) — он виден в любой точке
    прокрутки, поэтому OCR-проверка доказывает именно клик, а не
    случайное попадание кнопки в кадр.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        _SCROLL_TEMPLATE.format(
            text=html.escape(text),
            spacer=max(1, int(spacer_px)),
            target=html.escape(target),
            result=html.escape(result),
        ),
        encoding="utf-8")
    return path


# Медленная страница: кнопка появляется по таймеру. Первый взгляд после
# Enter её не видит — план обязан подождать и посмотреть снова, а не
# кликать вслепую.
SLOW_TEXT = "Neuro slow probe 4724"
SLOW_LOADING = "Loading 4724"
SLOW_TARGET = "Continue"
SLOW_RESULT = "Neuro waited it out 4724"
# Позже первого взгляка (3 с после Enter) и раньше второго (6.5 с и
# позже) — расчёт в browser_slow_plan.
SLOW_DELAY_S = 5.0

_SLOW_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>Neuro slow probe</title>
</head>
<body style="margin:0;font-family:Segoe UI,Arial,sans-serif;
             background:#ffffff;color:#111111">
<h1 style="font-size:44px;margin:40px 0 0 48px">{text}</h1>
<p id="loading" style="font-size:40px;margin:36px 0 0 48px;
   color:#555555">{loading}</p>
<button id="go" style="display:none;font-size:40px;padding:18px 44px;
        margin:36px 0 0 48px;border:4px solid #1a5fb4;border-radius:10px;
        background:#dbe9ff;color:#111111">{target}</button>
<p id="out" style="display:none;font-size:44px;margin:36px 0 0 48px;
   color:#0b6b2f">{result}</p>
<script>
setTimeout(function () {{
  document.getElementById('loading').style.display = 'none';
  document.getElementById('go').style.display = 'inline-block';
}}, {delay_ms});
document.getElementById('go').addEventListener('click', function () {{
  document.getElementById('out').style.display = 'block';
}});
</script>
</body>
</html>
"""


def write_slow_page(directory: Path, text: str = SLOW_TEXT,
                    loading: str = SLOW_LOADING,
                    target: str = SLOW_TARGET,
                    result: str = SLOW_RESULT,
                    delay_s: float = SLOW_DELAY_S,
                    name: str = "slow.html") -> Path:
    """Страница, которая «грузится»: видна строка загрузки, а кнопка
    скрыта в разметке и появляется через delay_s по таймеру.

    Результат скрыт до клика — OCR-проверка доказывает, что клик пришёлся
    по кнопке, а не по строке загрузки.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        _SLOW_TEMPLATE.format(
            text=html.escape(text),
            loading=html.escape(loading),
            target=html.escape(target),
            result=html.escape(result),
            delay_ms=max(0, int(delay_s * 1000)),
        ),
        encoding="utf-8")
    return path


# Восемь одинаковых кнопок: для OCR они неразличимы, различает их только
# заголовок карточки («Item 3») — фраза-якорь для click_text.
SIMILAR_TEXT = "Neuro similar probe 4725"
SIMILAR_TARGET = "Open"
SIMILAR_ITEMS = 8
SIMILAR_TARGET_ITEM = 3
# Ни одного слова результата нет в разметке до клика (и в тексте чужой
# кнопки): проверка не может пройти случайно.
SIMILAR_RESULT = "Correct choice unlocked"
SIMILAR_WRONG_PREFIX = "Wrong choice"


def similar_title(item: int) -> str:
    """Заголовок карточки — он же фраза-якорь для click_text."""
    return f"Item {item}"


_SIMILAR_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>Neuro similar probe</title>
<style>
.card {{ box-sizing:border-box; padding:24px;
         border:4px solid #9a9a9a; border-radius:12px }}
.card div {{ font-size:44px; font-weight:600; margin:0 0 20px 0 }}
.card button {{ font-size:40px; padding:16px 40px;
                border:4px solid #1a5fb4; border-radius:10px;
                background:#dbe9ff; color:#111111 }}
</style>
</head>
<body style="margin:0;font-family:Segoe UI,Arial,sans-serif;
             background:#ffffff;color:#111111">
<h1 style="font-size:44px;margin:40px 0 0 48px">{text}</h1>
<div style="display:grid;grid-template-columns:repeat(4,1fr);
            gap:24px;padding:24px 48px 48px 48px">
{cards}
</div>
<p id="out" style="display:none;position:fixed;left:48px;top:24px;
   font-size:44px;color:#0b6b2f;background:#ffffff;padding:8px 16px"></p>
<script>
var wanted = {wanted};
var result = {result};
var wrong = {wrong};
var buttons = document.querySelectorAll('button[data-item]');
for (var i = 0; i < buttons.length; i++) {{
  buttons[i].addEventListener('click', function (event) {{
    var card = event.currentTarget;
    var out = document.getElementById('out');
    out.textContent = card.getAttribute('data-item') === wanted
      ? result : wrong + ': ' + card.getAttribute('data-title');
    out.style.display = 'block';
  }});
}}
</script>
</body>
</html>
"""


def write_similar_page(directory: Path, text: str = SIMILAR_TEXT,
                       target: str = SIMILAR_TARGET,
                       target_item: int = SIMILAR_TARGET_ITEM,
                       items: int = SIMILAR_ITEMS,
                       result: str = SIMILAR_RESULT,
                       wrong_prefix: str = SIMILAR_WRONG_PREFIX,
                       name: str = "similar.html") -> Path:
    """Страница с одинаковыми кнопками: нужна одна — в карточке «Item N».

    Чужая кнопка показывает «Wrong choice: Item N», нужная — результат;
    закреплён (position:fixed), поэтому OCR-проверка доказывает именно
    выбор по якорю, а не первый попавшийся «Open».
    """
    if not 1 <= target_item <= items:
        raise ValueError(f"target item {target_item} outside 1..{items}")
    cards = "\n".join(
        f'<div class="card"><div>{html.escape(similar_title(n))}</div>'
        f'<button data-item="{n}"'
        f' data-title="{html.escape(similar_title(n))}">'
        f'{html.escape(target)}</button></div>'
        for n in range(1, items + 1))
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        _SIMILAR_TEMPLATE.format(
            text=html.escape(text),
            cards=cards,
            wanted=json.dumps(str(target_item)),
            result=json.dumps(result),
            wrong=json.dumps(wrong_prefix),
        ),
        encoding="utf-8")
    return path


# Нужное место на длинной странице: фраза спрятана в четвёртой главе,
# до неё несколько листаний. Главы одной высоты, у каждой свой текст —
# по числу листаний до цели видно, что это поиск, а не прыжок в конец.
FIND_TITLE = "Neuro field guide 5831"
FIND_TARGET = "hidden grove 4726"
FIND_CHAPTER_PX = 700
FIND_TARGET_CHAPTER = 4
FIND_NOTES = (
    "The field starts quiet. Every path here was walked before.",
    "Two stones mark the turn. Count them and go on.",
    "The map ends at the river. From here memory leads.",
    "Past the river the land opens wide.",
    "The trees give way to a long meadow.",
    "The last chapter closes the guide. Nothing follows.",
)

_CHAPTER_TEMPLATE = """<section
style="min-height:{height}px;padding:24px 48px 0 48px">
<h2 style="font-size:36px;margin:0">Chapter {number}</h2>
<p style="font-size:30px;max-width:1100px;margin:16px 0 0">{note}</p>
{place}
</section>
"""

# Без рамки вокруг фразы. Живой прогон 2026-11-24: фраза в рамке 4 px
# была на экране, глаза её не прочитали — Tesseract (psm 11) не читает
# текст внутри замкнутой рамки, даже 2 px. Жёлтая подложка без рамки
# читается с уверенностью 96–97.
_PLACE_TEMPLATE = (
    '<p style="display:inline-block;font-size:40px;margin:24px 0 0;'
    'padding:12px 24px;border-radius:10px;background:#fff3c4;'
    'color:#111111">{target}</p>')

_FIND_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>{title}</title>
</head>
<body style="margin:0;font-family:Segoe UI,Arial,sans-serif;
             background:#ffffff;color:#111111">
<h1 style="font-size:44px;margin:40px 0 0 48px">{title}</h1>
{chapters}
</body>
</html>
"""


def write_find_page(directory: Path, title: str = FIND_TITLE,
                    target: str = FIND_TARGET,
                    include_target: bool = True,
                    name: str = "find.html") -> Path:
    """Страница из шести глав с фразой в четвёртой.

    include_target=False — фразы на странице нет вовсе: единственный
    честный ответ — «не нашла» после листания до конца.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    chapters = "".join(
        _CHAPTER_TEMPLATE.format(
            height=FIND_CHAPTER_PX, number=number,
            note=html.escape(note),
            place="" if not (include_target
                             and number == FIND_TARGET_CHAPTER) else
            _PLACE_TEMPLATE.format(target=html.escape(target)))
        for number, note in enumerate(FIND_NOTES, start=1))
    path = directory / name
    path.write_text(
        _FIND_TEMPLATE.format(title=html.escape(title), chapters=chapters),
        encoding="utf-8")
    return path


def probe_url(path: Path) -> str:
    """file:/// URL для адресной строки браузера."""
    return Path(path).resolve().as_uri()


# Вежливость с вкладками: рабочая страница и страница, изображающая
# чужую вкладку (открытую человеком). Фоны — белая и тёмная: смена
# вкладки переворачивает весь экран (verify считает пиксель изменившимся
# от разницы 24 оттенков — два светлых фона он бы не различил). Слова
# разные целиком — проверка одной страницы не может сойти за другую.
TABS_WORK_TEXT = "Neuro work here 4733"
TABS_OTHER_TEXT = "Human page stays 5820"

_TABS_TEMPLATE = """<!doctype html>
<html lang="en" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>{title}</title>
</head>
<body style="margin:0;min-height:100vh;background:{background};
             font-family:Segoe UI,Arial,sans-serif">
<div style="display:inline-block;margin:60px 0 0 60px;padding:40px 56px;
            background:#ffffff;color:#111111;border-radius:16px">
<h1 style="font-size:48px;margin:0">{text}</h1>
<p style="font-size:28px;margin:24px 0 0">{note}</p>
</div>
</body>
</html>
"""


def write_tabs_pages(directory: Path, work: str = TABS_WORK_TEXT,
                     other: str = TABS_OTHER_TEXT,
                     stamp: str = "probe") -> tuple[Path, Path]:
    """Две страницы browser_tabs: рабочая и «чужая» (изображает вкладку,
    открытую человеком). Текст обеих — на белой карточке, чтобы OCR
    читал его одинаково. Возвращает пути (рабочая, чужая)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    pages = (
        ("work", "Neuro tabs work", work, "#ffffff", "Neuro's own tab"),
        ("other", "Neuro other tab", other, "#1d2b4f",
         "a neighbour tab: read it, never type over it"),
    )
    paths = []
    for name, title, text, background, note in pages:
        path = directory / f"tabs-{name}-{stamp}.html"
        path.write_text(
            _TABS_TEMPLATE.format(
                title=title, text=html.escape(text), background=background,
                note=note),
            encoding="utf-8")
        paths.append(path)
    return paths[0], paths[1]
