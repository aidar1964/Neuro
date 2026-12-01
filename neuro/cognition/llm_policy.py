"""neuro.cognition.llm_policy — «умные руки»: что может план от модели.

Модель составляет план, но границы ставит код (§37.2: LLM не управляет
компьютером — песочница и Guardian без изменений). Нарушенный план
отбрасывается ДО исполнения, текст нарушения уходит модели на вторую
попытку. Правила и текст подсказки для модели живут здесь же — в одном
месте, чтобы код и слова не разошлись.

Первая версия — чтение и клавиатура:
- кликов нет: click_text и press_target запрещены. На сайте под чужим
  аккаунтом «нравится» и «отправить» — это клик или ввод в поле;
- три приложения: Калькулятор, Блокнот и браузер Edge;
- печатать и нажимать — только после launch_or_focus / focus_window:
  вслепую в неизвестное окно не печатаем;
- в браузере печатается только адрес из ALLOWED_URL_HOSTS (и file:///)
  и только следом за ctrl+l / ctrl+t — то есть в адресную строку, не в
  поле страницы; свою вкладку закрываем только вежливо (only_if_text),
  иначе ctrl+w закроет чужую;
- клавиши — из короткого списка: win+l и alt+f4 в нём нет.

Расширять список — решение создателя, а не модели и не плана.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from neuro.cognition.plan import Plan

CALCULATOR_PROCESSES = frozenset({"calculatorapp.exe", "calc.exe"})
NOTEPAD_PROCESSES = frozenset({"notepad.exe"})
BROWSER_PROCESSES = frozenset({"msedge.exe", "chrome.exe"})

# Слово в слово как у готовых сценариев (handlers.py): модель пишет те же
# параметры, что и план, написанный человеком.
NOTEPAD_WINDOW = {
    "title_words": ["блокнот", "notepad"],
    "processes": ["notepad.exe"],
}
BROWSER_WINDOW = {
    "title_words": ["microsoft edge", "edge", "google chrome", "chrome"],
    "processes": ["msedge.exe", "chrome.exe"],
}
ALLOWED_SEARCH_QUERIES = {
    "calculator": frozenset({"калькулятор"}),
    "notepad": frozenset({"блокнот", "notepad"}),
    "browser": frozenset({"edge", "msedge", "microsoft edge"}),
}

ALLOWED_URL_HOSTS = (
    "example.com", "en.wikipedia.org", "7-zip.org", "rust-lang.org")
LOCAL_URL_PREFIX = "file:///"
MAX_URL_CHARS = 200
MAX_TYPED_CHARS = 2000

CLICK_KINDS = frozenset({"click_text", "press_target"})
ADDRESS_KEYS = frozenset({"ctrl+l", "ctrl+t"})
TYPING_KINDS = frozenset({"type_text", "type_char"})
VERIFY_KINDS = frozenset({"read_display", "verify_text_visible",
                          "scroll_to_text"})

_COMMON_KEYS = frozenset({
    "enter", "esc", "escape", "delete", "del", "backspace",
    "up", "down", "end", "pagedown"})
ALLOWED_KEYS = {
    "calculator": _COMMON_KEYS,
    "notepad": _COMMON_KEYS | {"tab", "ctrl+a"},
    "browser": _COMMON_KEYS | {"ctrl+a", "ctrl+l", "ctrl+t", "ctrl+w",
                               "ctrl+r"},
}

_APPS = (
    ("calculator", CALCULATOR_PROCESSES),
    ("notepad", NOTEPAD_PROCESSES),
    ("browser", BROWSER_PROCESSES),
)


def _app_of_processes(processes: Sequence | None) -> str | None:
    names = {str(name).lower() for name in processes or ()}
    for app, known in _APPS:
        if names & known:
            return app
    return None


def _normalise_key(key: object) -> str:
    return "+".join(part.strip().lower()
                    for part in str(key).split("+") if part.strip())


def is_allowed_url(text: object) -> bool:
    """Адрес с разрешённого сайта (со схемой или без, с www или без) либо
    file:///. Пробелы недопустимы: с ними адресная строка превращается
    в поисковый запрос."""
    value = str(text).strip().lower()
    if not value or len(value) > MAX_URL_CHARS or any(
            char.isspace() for char in value):
        return False
    if value.startswith(LOCAL_URL_PREFIX):
        return True
    for scheme in ("https://", "http://"):
        if value.startswith(scheme):
            value = value[len(scheme):]
    host = value.partition("/")[0].removeprefix("www.")
    return host in ALLOWED_URL_HOSTS


def _typed_target(step_app: str | None, current: str | None) -> str | None:
    return step_app if step_app is not None else current


def policy_violations(plan: Plan) -> list[str]:
    """Нарушения «умных рук» планом; пустой список — план чист.

    current — приложение, которое план открыл или поднял последним: шаги
    без своего window действуют в нём.
    """
    problems: list[str] = []
    current: str | None = None
    previous_key: str | None = None
    for step in plan.steps:
        params: Mapping = step.params
        if step.kind in CLICK_KINDS:
            problems.append(
                f"step {step.id!r}: {step.kind} is not allowed — "
                f"the model may not click")
            continue

        step_app = None
        window = params.get("window")
        if window:
            step_app = _app_of_processes(window.get("processes"))
            if step_app is None:
                problems.append(
                    f"step {step.id!r}: unknown application in window."
                    f"processes — only Calculator, Notepad and Edge")
                continue

        if step.kind == "launch_or_focus":
            app = step_app or "calculator"
            query = str(params.get("search_query", "калькулятор")).strip()
            if query.lower() not in ALLOWED_SEARCH_QUERIES[app]:
                problems.append(
                    f"step {step.id!r}: search_query {query!r} is not "
                    f"allowed — only Calculator, Notepad and Edge")
                continue
            current, previous_key = app, None
            continue

        if step.kind == "focus_window":
            # window обязателен по схеме, неизвестное приложение отброшено
            # выше: здесь step_app — одно из трёх.
            current, previous_key = step_app, None
            continue

        if step_app is not None:
            current = step_app

        if step.kind not in ("type_text", "type_char", "press_key"):
            continue

        where = _typed_target(step_app, current)
        if where is None:
            problems.append(
                f"step {step.id!r}: {step.kind} before any application "
                f"is opened — launch_or_focus or focus_window first")
            continue

        if step.kind == "type_text":
            text = str(params.get("text", ""))
            if where == "browser":
                if previous_key not in ADDRESS_KEYS:
                    problems.append(
                        f"step {step.id!r}: in the browser type_text goes "
                        f"only into the address bar — right after "
                        f"press_key ctrl+l or ctrl+t")
                elif not is_allowed_url(text):
                    problems.append(
                        f"step {step.id!r}: {text!r} is not an allowed "
                        f"address — only " + ", ".join(ALLOWED_URL_HOSTS)
                        + f" and {LOCAL_URL_PREFIX}")
            elif len(text) > MAX_TYPED_CHARS:
                problems.append(
                    f"step {step.id!r}: type_text longer than "
                    f"{MAX_TYPED_CHARS} characters")
        elif step.kind == "type_char" and where == "browser":
            problems.append(
                f"step {step.id!r}: type_char is not allowed in the "
                f"browser — type the whole address with type_text")
        elif step.kind == "press_key":
            key = _normalise_key(params.get("key", ""))
            if key not in ALLOWED_KEYS[where]:
                allowed = ", ".join(sorted(ALLOWED_KEYS[where]))
                problems.append(
                    f"step {step.id!r}: key {key!r} is not allowed in "
                    f"{where} — allowed: {allowed}")
            elif (where == "browser" and key == "ctrl+w"
                  and not (params.get("verify") is False
                           and params.get("only_if_text"))):
                problems.append(
                    f"step {step.id!r}: ctrl+w closes a tab — it needs "
                    f'verify=false and only_if_text (a phrase visible on '
                    f"the tab she opened), or it may close a human's tab")
            previous_key = key

    return problems


def missing_verification(plan: Plan) -> str | None:
    """План что-то печатает и никак не проверяет результат; None — проверка
    есть (или печатать нечего). Это правило качества, а не граница:
    make_plan переспрашивает модель один раз, а с последней попытки берёт
    план как есть — безопасный план без проверки лучше проваленной задачи.
    Одной подсказки в тексте мало: живая модель 2026-11-24 про Блокнот
    проверку забыла."""
    last_typed = max(
        (index for index, step in enumerate(plan.steps)
         if step.kind in TYPING_KINDS), default=None)
    if last_typed is None or any(
            step.kind in VERIFY_KINDS for step in plan.steps[last_typed + 1:]):
        return None
    return (f"step {plan.steps[last_typed].id!r}: nothing verifies the "
            f"result — add read_display (Calculator) or verify_text_visible "
            f"with window (Notepad, browser) after the last typed step")


def rules_text() -> str:
    """Раздел подсказки о компьютере Нейро и её границах — из тех же
    констант, что проверяет policy_violations."""

    def snippet(window: dict, query: str) -> str:
        return json.dumps({"window": window, "search_query": query},
                          ensure_ascii=False)

    common = ", ".join(sorted(_COMMON_KEYS))
    return f"""О компьютере Нейро и её границах (границы проверяет код: нарушенный план отброшен):
- Калькулятор: launch_or_focus без параметров. Выражение набирай одним type_text ("25*4="), а не по символу; шаги «Калькулятор: ...» — только для него.
- Блокнот: launch_or_focus с params {snippet(NOTEPAD_WINDOW, "блокнот")} → стереть старый текст (press_key "ctrl+a", затем press_key "delete") → type_text (текст записки) → verify_text_visible (та же фраза и window) — Нейро читает экран и убеждается, что записка на месте.
- Браузер один — Microsoft Edge: launch_or_focus с params {snippet(BROWSER_WINDOW, "edge")}. Chrome не используй. Первым шагом задачи в браузере — launch_or_focus.
- В браузере работай только в своей вкладке и ничего не кликай: press_key "ctrl+t" → type_text (адрес, pace 6) → press_key "enter" → wait и проверка или листание → press_key "ctrl+w" с verify=false, only_if_text (фраза, которая видна на открывшейся странице) и window.
- Ссылки — только с этих сайтов: {", ".join(ALLOWED_URL_HOSTS)} и file:/// (локальные страницы). Другие сайты не открывать.
- Кликать нельзя: click_text и press_target не используй. "=" в Калькуляторе — последний символ выражения.
- Закончи план проверкой результата, иначе Нейро не узнает, что всё получилось: в Калькуляторе — read_display, в Блокноте — verify_text_visible с window; в браузере verify_text_visible идёт до закрытия вкладки.
- Печатать (type_text, type_char) и нажимать клавиши можно только после launch_or_focus или focus_window. В браузере type_text — только адрес и только сразу после ctrl+l или ctrl+t; type_char в браузере нельзя.
- Разрешённые клавиши: {common}; в Блокноте ещё tab и ctrl+a; в браузере ещё ctrl+a, ctrl+l, ctrl+t, ctrl+w, ctrl+r.
- Все параметры шага пиши внутрь params.
- Если цель недостижима шагами из каталога, требует другого приложения, сайта не из списка, кликов или действий в интернете от имени человека (сообщения, покупки, лайки) — НЕ составляй план. Верни только {{"error": "unsupported_goal", "why": "короткая причина по-русски"}}."""
