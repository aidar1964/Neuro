"""neuro.__main__ — точка входа.

Запуск: python -m neuro [--scenario calculator]
       python -m neuro --task "цель своими словами" [--plan-only]
Boot: Started → IdentityLoaded → SnapshotSaved → LoopReady.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import signal
import sys
import time

from neuro.body.display_ocr import DisplayOcrError, TesseractDisplayReader
from neuro.core.event_log import EventLog
from neuro.core.events import EventBus
from neuro.core.loop import Runtime
from neuro.core.snapshot import SnapshotStore
from neuro.paths import project_root


def _policy_path():
    return project_root() / "config" / "sandbox_policy.yaml"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m neuro")
    parser.add_argument(
        "--scenario",
        choices=["calculator", "calculator_expression", "notepad",
                 "notepad_note", "browser", "browser_action",
                 "browser_moving", "browser_decoy", "browser_form",
                 "browser_form_error", "browser_popup", "browser_404",
                 "browser_scroll", "browser_slow", "browser_many_similar",
                 "browser_tabs", "browser_find"],
        default=None,
    )
    parser.add_argument(
        "--angle", type=int, default=40,
        help="Angle in degrees for the calculator scenario (e.g. 45)",
    )
    parser.add_argument(
        "--eyes",
        choices=["uia", "ocr", "vision"],
        default=None,
        help=(
            "Calculator target mode: UIA, UIA-localized OCR, or "
            "UIA-free visual localization."
        ),
    )
    parser.add_argument(
        "--task",
        default=None,
        metavar="GOAL",
        help=(
            "Free-form goal in plain words: a local model (LM Studio) "
            "composes the plan and Neuro executes it. The model is "
            "loaded onto the GPU only while it thinks and is unloaded "
            "right after."
        ),
    )
    parser.add_argument(
        "--plan-only",
        action="store_true",
        help=(
            "With --task: compose and print the plan, touch nothing on "
            "the screen."
        ),
    )
    parser.add_argument(
        "--keep-model", type=int, default=0, metavar="MINUTES",
        help=(
            "With --task: keep the local model loaded for MINUTES after "
            "planning, for a series of tasks (default 0: unload right "
            "after thinking)."
        ),
    )
    parser.add_argument(
        "--gpu", type=float, default=None, metavar="0.0-1.0",
        help=(
            "With --task/--chat: share of the local model put on the "
            "video card (default 0.9). Lower it when something else is "
            "using the video card, e.g. VTube Studio: --gpu 0.8."
        ),
    )
    parser.add_argument(
        "--chat",
        action="store_true",
        help=(
            "Talk to Neuro in the terminal: she answers in Russian and "
            "knows she is talking to her creator. Nothing on the screen "
            "is touched. Exit: 'выход' or Ctrl+C."
        ),
    )
    parser.add_argument(
        "--avatar",
        action="store_true",
        help=(
            "Reflect Neuro's mood on the VTube Studio avatar: connect "
            "to the local VTS API (ws://127.0.0.1:3431) before the "
            "scenario and show surprise/joy/annoyance/interest. "
            "Requires --scenario, --task or --chat."
        ),
    )
    parser.add_argument(
        "--avatar-demo",
        action="store_true",
        help=(
            "Connect to VTube Studio, show the four avatar reactions "
            "for a few seconds and exit. No scenario, no screen "
            "actions, no event log."
        ),
    )
    parser.add_argument(
        "--vts-url",
        default=None,
        metavar="WS_URL",
        help=(
            "VTube Studio API address (default ws://127.0.0.1:3431). "
            "Only localhost is allowed."
        ),
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help=(
            "Resume a paused plan from snapshot state (PlanPaused "
            "progress; §30 Phase 3: interrupt/resume)."
        ),
    )
    parser.add_argument(
        "--url",
        default=None,
        help=(
            "browser scenario: URL to type into the address bar "
            "(default: local probe page with deterministic text)."
        ),
    )
    parser.add_argument(
        "--expect-text",
        default=None,
        help=(
            "browser scenario: text that must be visible after "
            "navigation (default: the probe page text)."
        ),
    )
    parser.add_argument(
        "--button-text",
        default=None,
        help=(
            "browser_action/browser_form scenario: visible label of the "
            "button to find and click (default: the probe page button)."
        ),
    )
    parser.add_argument(
        "--field-text",
        default=None,
        help=(
            "browser_form scenario: visible single-word label of the "
            "input field to click (default: the probe page field)."
        ),
    )
    parser.add_argument(
        "--field-value",
        default=None,
        help=(
            "browser_form scenarios: correct text to type into the "
            "field (default: the probe page value)."
        ),
    )
    parser.add_argument(
        "--wrong-value",
        default=None,
        help=(
            "browser_form_error scenario: wrong value to submit first "
            "(default: the probe page wrong value)."
        ),
    )
    parser.add_argument(
        "--error-text",
        default=None,
        help=(
            "browser_form_error scenario: validation error text to "
            "verify (default: the probe page error)."
        ),
    )
    parser.add_argument(
        "--rounds", type=int, default=None,
        help=(
            "browser_moving scenario: how many times the moving button "
            "must be found and clicked (default: 5)."
        ),
    )
    parser.add_argument(
        "--button-scale", type=float, default=None,
        help=(
            "browser_moving scenario: button size multiplier "
            "(1.0 default; 0.5 half size, 0.25 quarter)."
        ),
    )
    parser.add_argument(
        "--button-color", default=None,
        help=(
            "browser_moving scenario: button colour as a preset "
            "(default, blue, red, green, yellow, white, gray, black) "
            "or #RRGGBB. Text colour is auto-contrasted."
        ),
    )
    parser.add_argument(
        "--button-text-color", default=None,
        help="browser_moving scenario: override the text colour (#RRGGBB).",
    )
    parser.add_argument(
        "--upscale", type=float, default=None,
        help=(
            "browser_moving scenario: image upscale before OCR "
            "(default 2.0; raise for very small buttons)."
        ),
    )
    parser.add_argument(
        "--without-target", action="store_true",
        help=(
            "browser_decoy scenario: page has look-alike labels only, so "
            "the correct answer is 'not found' (no click must happen). "
            "browser_find scenario: the long page does not contain the "
            "phrase, so she must page to the end and admit it."
        ),
    )
    parser.add_argument(
        "--item", type=int, default=None,
        help=(
            "browser_many_similar scenario: which card to open, by its "
            "title 'Item N' (default: 3)."
        ),
    )
    vision = parser.add_mutually_exclusive_group()
    vision.add_argument(
        "--vision-live", action="store_true",
        help=(
            "open a separate 'Neuro eyes' window showing what OCR sees "
            "right now: gray boxes = recognized words, green = the word "
            "she chose, red dot = the click point. Keep the window OFF "
            "the target app window: her vision is a screen capture, an "
            "overlay would blind her."
        ),
    )
    vision.add_argument(
        "--vision-overlay", action="store_true",
        help=(
            "draw the same boxes directly ON the target app window, "
            "just for you: the overlay is click-through and excluded "
            "from screen captures (SetWindowDisplayAffinity, "
            "Win10 2004+), so Neuro cannot see it. On older Windows "
            "the overlay is refused instead of blinding her."
        ),
    )
    return parser


async def _amain(runtime: Runtime) -> None:
    loop = asyncio.get_running_loop()
    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, runtime.request_stop)
    except NotImplementedError:
        pass
    await runtime.run()


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()

    if args.task and args.scenario:
        parser.error("--task cannot be combined with --scenario")
    if args.chat and (args.scenario or args.task):
        parser.error("--chat cannot be combined with --scenario or --task")
    if (args.plan_only or args.keep_model) and not args.task:
        parser.error("--plan-only/--keep-model require --task")
    if args.keep_model < 0:
        parser.error("--keep-model must be 0 or more minutes")
    if args.gpu is not None and not (args.task or args.chat):
        parser.error("--gpu requires --task or --chat")
    if args.gpu is not None and not 0.0 <= args.gpu <= 1.0:
        parser.error("--gpu must be between 0.0 and 1.0")
    if args.eyes is not None and args.scenario is None and not args.task:
        parser.error("--eyes requires --scenario calculator")
    if args.resume and args.scenario is None:
        parser.error("--resume requires --scenario calculator")
    if (args.url or args.expect_text) and args.scenario not in (
            "browser", "browser_action", "browser_moving", "browser_decoy",
            "browser_form", "browser_form_error", "browser_popup",
            "browser_404", "browser_scroll", "browser_slow",
            "browser_many_similar", "browser_find"):
        parser.error(
            "--url/--expect-text require --scenario browser, "
            "browser_action, browser_moving, browser_decoy, "
            "browser_form, browser_form_error, browser_popup, "
            "browser_404, browser_scroll, browser_slow, "
            "browser_many_similar or browser_find")
    if args.scenario == "browser_find" and args.url and not args.expect_text:
        parser.error(
            "--scenario browser_find with --url needs --expect-text: "
            "the phrase to page down to")
    if args.avatar and not (args.scenario or args.task or args.chat):
        parser.error("--avatar requires --scenario, --task or --chat")
    if args.avatar_demo and (args.scenario or args.task or args.chat
                             or args.avatar):
        parser.error(
            "--avatar-demo cannot be combined with "
            "--scenario/--task/--chat/--avatar")
    if args.vts_url is not None and not (args.avatar or args.avatar_demo):
        parser.error("--vts-url requires --avatar or --avatar-demo")

    from neuro.avatar.vtube_studio import DEFAULT_URL, parse_local_url

    vts_url = args.vts_url or DEFAULT_URL
    try:
        parse_local_url(vts_url)
    except ValueError as exc:
        parser.error(str(exc))

    root = project_root()
    token_path = root / "data" / "avatar" / "vtube_studio_token.json"

    if args.avatar_demo:
        from neuro.avatar.demo import run_demo
        from neuro.avatar.vtube_studio import (
            VtubeStudioClient,
            VtubeStudioError,
        )

        try:
            asyncio.run(run_demo(
                VtubeStudioClient(vts_url, token_path=token_path)))
            return 0
        except VtubeStudioError as exc:
            print(json.dumps({"event": "AvatarDemoFailed",
                              "error": str(exc)}, ensure_ascii=False))
            return 2
        except KeyboardInterrupt:
            return 130

    # Runtime строится до hook: scenario_fn читает runtime.state.focus
    # для --resume (прогресс плана из snapshot).
    from neuro.emotion.engine import EmotionEngine

    runtime = Runtime(
        log=EventLog(root / "data" / "event_log" / "events.jsonl"),
        snapshot_store=SnapshotStore(root / "data" / "snapshots"),
        identity_config=root / "config" / "identity.yaml",
        identity_integrity=root / "data" / "identity.sha256",
        bus=EventBus(),
        emotion_engine=EmotionEngine(),
    )

    if args.scenario or args.task or args.chat:
        from neuro.body.factory import build_production_body

        eyes = args.eyes or "ocr"
        display_reader = None
        finder = None
        if eyes in {"ocr", "vision"}:
            try:
                display_reader = TesseractDisplayReader()
                display_reader.check_capabilities(
                    ("eng", "rus") if eyes == "vision" else ("eng",))
            except DisplayOcrError as exc:
                print(json.dumps({
                    "event": "VisionCapabilityRejected",
                    "eyes": eyes,
                    "error": str(exc),
                }, ensure_ascii=False))
                return 2
        if eyes == "vision":
            from neuro.body.visual_locator import CalculatorVisualTargetFinder

            finder = CalculatorVisualTargetFinder()
        else:
            from neuro.body.uia_locator import UiaTargetFinder

            finder = UiaTargetFinder()

        policy = _policy_path()

        def factory(rt):
            return build_production_body(
                rt.emit,
                policy,
                use_uia_resolver=eyes != "vision",
            )

        from neuro.cognition.handlers import (
            HANDLERS,
            browser_404_plan,
            browser_action_plan,
            browser_form_error_plan,
            browser_form_plan,
            browser_find_plan,
            browser_many_similar_plan,
            browser_moving_plan,
            browser_plan,
            browser_popup_plan,
            browser_scroll_plan,
            browser_slow_plan,
            browser_tabs_plan,
            calculator_expression_plan,
            calculator_plan,
            notepad_note_plan,
            notepad_plan,
        )
        from neuro.cognition.runner import run_plan
        from neuro.memory.store import MemoryStore

        memory_store = MemoryStore(root / "data" / "memory")

        plans = {
            "calculator": calculator_plan,
            "calculator_expression": calculator_expression_plan,
            "notepad": notepad_plan,
            "notepad_note": notepad_note_plan,
        }

        if args.scenario == "browser":
            from neuro.scenarios.browser_probe import (
                PROBE_TEXT,
                probe_url,
                write_probe_page,
            )

            expected_text = args.expect_text or PROBE_TEXT
            if args.url:
                url = args.url
            else:
                probe_path = write_probe_page(
                    root / "data" / "browser_probe",
                    name=f"index-{int(time.time())}.html")
                # Уникальное имя файла: повторный запуск — снова
                # настоящая навигация, и кэш file:// не отдаёт старую
                # страницу (query-строка для file:// не помогает).
                url = probe_url(probe_path)
            plans["browser"] = (
                lambda: browser_plan(url, expected_text))
        elif args.scenario == "browser_action":
            from neuro.scenarios.browser_probe import (
                ACTION_BUTTON,
                ACTION_RESULT,
                probe_url,
                write_action_page,
            )

            button_text = args.button_text or ACTION_BUTTON
            expected_text = args.expect_text or ACTION_RESULT
            if args.url:
                url = args.url
            else:
                action_path = write_action_page(
                    root / "data" / "browser_probe",
                    name=f"action-{int(time.time())}.html")
                url = probe_url(action_path)
            plans["browser_action"] = (
                lambda: browser_action_plan(
                    url, expected_text, button_text))
        elif args.scenario == "browser_moving":
            from neuro.scenarios.browser_probe import (
                MOVING_BUTTON,
                MOVING_RESULT,
                MOVING_ROUNDS,
                MOVING_SCALE,
                probe_url,
                resolve_color,
                text_color_for,
                write_moving_page,
            )

            button_text = args.button_text or MOVING_BUTTON
            expected_text = args.expect_text or MOVING_RESULT
            rounds = args.rounds or MOVING_ROUNDS
            scale = args.button_scale or MOVING_SCALE
            upscale = args.upscale or 2.0
            try:
                background = resolve_color(args.button_color)
                text_color = resolve_color(args.button_text_color)
            except ValueError as exc:
                parser.error(str(exc))
            if background and not text_color:
                text_color = text_color_for(background)
            if args.url:
                url = args.url
            else:
                moving_path = write_moving_page(
                    root / "data" / "browser_probe", rounds=rounds,
                    scale=scale, background=background,
                    text_color=text_color,
                    name=f"moving-{int(time.time())}.html")
                url = probe_url(moving_path)
            plans["browser_moving"] = (
                lambda: browser_moving_plan(
                    url, expected_text, button_text, rounds,
                    upscale=upscale,
                    # Мелкая кнопка (страница 0.5/0.25) требует больше
                    # проходов OCR: поднимаем потолок осознанно.
                    locate_budget_ms=6000.0 if scale >= 0.5 else 15000.0))
        elif args.scenario == "browser_decoy":
            from neuro.scenarios.browser_probe import (
                DECOY_RESULT,
                DECOY_TARGET,
                probe_url,
                write_decoy_page,
            )

            button_text = args.button_text or DECOY_TARGET
            expected_text = args.expect_text or DECOY_RESULT
            if args.url:
                url = args.url
            else:
                decoy_path = write_decoy_page(
                    root / "data" / "browser_probe",
                    include_target=not args.without_target,
                    name=f"decoy-{int(time.time())}.html")
                url = probe_url(decoy_path)
            plans["browser_decoy"] = (
                lambda: browser_action_plan(
                    url, expected_text, button_text))
        elif args.scenario == "browser_form":
            from neuro.scenarios.browser_probe import (
                FORM_BUTTON,
                FORM_FIELD,
                FORM_RESULT_PREFIX,
                FORM_RESULT_SUFFIX,
                FORM_TEXT,
                FORM_VALUE,
                probe_url,
                write_form_page,
            )

            field_text = args.field_text or FORM_FIELD
            field_value = args.field_value or FORM_VALUE
            button_text = args.button_text or FORM_BUTTON
            expected_text = args.expect_text or (
                f"{FORM_RESULT_PREFIX} {field_value} {FORM_RESULT_SUFFIX}")
            if args.url:
                url = args.url
            else:
                form_path = write_form_page(
                    root / "data" / "browser_probe",
                    text=FORM_TEXT, field=field_text, button=button_text,
                    name=f"form-{int(time.time())}.html")
                url = probe_url(form_path)
            plans["browser_form"] = (
                lambda: browser_form_plan(
                    url, expected_text, field_text, field_value,
                    button_text))
        elif args.scenario == "browser_form_error":
            from neuro.scenarios.browser_probe import (
                FORM_ERROR_BUTTON,
                FORM_ERROR_FIELD,
                FORM_ERROR_MESSAGE,
                FORM_ERROR_TEXT,
                FORM_ERROR_VALUE,
                FORM_ERROR_WRONG,
                FORM_RESULT_PREFIX,
                FORM_RESULT_SUFFIX,
                probe_url,
                write_form_error_page,
            )

            field_text = args.field_text or FORM_ERROR_FIELD
            field_value = args.field_value or FORM_ERROR_VALUE
            wrong_value = args.wrong_value or FORM_ERROR_WRONG
            button_text = args.button_text or FORM_ERROR_BUTTON
            error_text = args.error_text or FORM_ERROR_MESSAGE
            expected_text = args.expect_text or (
                f"{FORM_RESULT_PREFIX} {field_value} {FORM_RESULT_SUFFIX}")
            if args.url:
                url = args.url
            else:
                form_path = write_form_error_page(
                    root / "data" / "browser_probe",
                    text=FORM_ERROR_TEXT, field=field_text,
                    button=button_text, correct=field_value,
                    error=error_text,
                    name=f"form-error-{int(time.time())}.html")
                url = probe_url(form_path)
            plans["browser_form_error"] = (
                lambda: browser_form_error_plan(
                    url, expected_text, error_text, field_text,
                    wrong_value, field_value, button_text))
        elif args.scenario == "browser_popup":
            from neuro.scenarios.browser_probe import (
                POPUP_BANNER,
                POPUP_DISMISS,
                POPUP_RESULT,
                POPUP_TARGET,
                POPUP_TEXT,
                probe_url,
                write_popup_page,
            )

            target_text = args.button_text or POPUP_TARGET
            expected_text = args.expect_text or POPUP_RESULT
            if args.url:
                url = args.url
            else:
                popup_path = write_popup_page(
                    root / "data" / "browser_probe",
                    text=POPUP_TEXT, banner=POPUP_BANNER,
                    dismiss=POPUP_DISMISS, target=target_text,
                    name=f"popup-{int(time.time())}.html")
                url = probe_url(popup_path)
            plans["browser_popup"] = (
                lambda: browser_popup_plan(
                    url, expected_text, POPUP_BANNER, POPUP_DISMISS,
                    target_text))
        elif args.scenario == "browser_404":
            from neuro.scenarios.browser_probe import (
                MISSING_EXPECTED,
                MISSING_SUB,
                MISSING_TEXT,
                probe_url,
                write_missing_page,
            )

            expected_text = args.expect_text or MISSING_EXPECTED
            if args.url:
                url = args.url
            else:
                missing_path = write_missing_page(
                    root / "data" / "browser_probe",
                    text=MISSING_TEXT, sub=MISSING_SUB,
                    name=f"missing-{int(time.time())}.html")
                url = probe_url(missing_path)
            plans["browser_404"] = (
                lambda: browser_404_plan(url, expected_text))
        elif args.scenario == "browser_scroll":
            from neuro.scenarios.browser_probe import (
                SCROLL_RESULT,
                SCROLL_TARGET,
                SCROLL_TEXT,
                probe_url,
                write_scroll_page,
            )

            target_text = args.button_text or SCROLL_TARGET
            expected_text = args.expect_text or SCROLL_RESULT
            if args.url:
                url = args.url
            else:
                scroll_path = write_scroll_page(
                    root / "data" / "browser_probe",
                    text=SCROLL_TEXT, target=target_text,
                    name=f"scroll-{int(time.time())}.html")
                url = probe_url(scroll_path)
            plans["browser_scroll"] = (
                lambda: browser_scroll_plan(
                    url, expected_text, target_text))
        elif args.scenario == "browser_slow":
            from neuro.scenarios.browser_probe import (
                SLOW_RESULT,
                SLOW_TARGET,
                SLOW_TEXT,
                probe_url,
                write_slow_page,
            )

            target_text = args.button_text or SLOW_TARGET
            expected_text = args.expect_text or SLOW_RESULT
            if args.url:
                url = args.url
            else:
                slow_path = write_slow_page(
                    root / "data" / "browser_probe",
                    text=SLOW_TEXT, target=target_text,
                    name=f"slow-{int(time.time())}.html")
                url = probe_url(slow_path)
            plans["browser_slow"] = (
                lambda: browser_slow_plan(
                    url, expected_text, target_text))
        elif args.scenario == "browser_many_similar":
            from neuro.scenarios.browser_probe import (
                SIMILAR_ITEMS,
                SIMILAR_RESULT,
                SIMILAR_TARGET,
                SIMILAR_TARGET_ITEM,
                SIMILAR_TEXT,
                probe_url,
                similar_title,
                write_similar_page,
            )

            target_item = (SIMILAR_TARGET_ITEM if args.item is None
                           else args.item)
            if not 1 <= target_item <= SIMILAR_ITEMS:
                parser.error(f"--item must be 1..{SIMILAR_ITEMS}")
            target_text = args.button_text or SIMILAR_TARGET
            expected_text = args.expect_text or SIMILAR_RESULT
            if args.url:
                url = args.url
            else:
                similar_path = write_similar_page(
                    root / "data" / "browser_probe",
                    text=SIMILAR_TEXT, target=target_text,
                    target_item=target_item,
                    name=f"similar-{int(time.time())}.html")
                url = probe_url(similar_path)
            plans["browser_many_similar"] = (
                lambda: browser_many_similar_plan(
                    url, expected_text, target_text,
                    similar_title(target_item)))
        elif args.scenario == "browser_find":
            from neuro.scenarios.browser_probe import (
                FIND_TARGET,
                probe_url,
                write_find_page,
            )

            target_text = args.expect_text or FIND_TARGET
            if args.url:
                url = args.url
            else:
                find_path = write_find_page(
                    root / "data" / "browser_probe",
                    include_target=not args.without_target,
                    name=f"find-{int(time.time())}.html")
                url = probe_url(find_path)
            plans["browser_find"] = (
                lambda: browser_find_plan(url, target_text))
        elif args.scenario == "browser_tabs":
            # Две страницы (рабочая и «чужая»), поэтому --url не принимается.
            from neuro.scenarios.browser_probe import (
                TABS_OTHER_TEXT,
                TABS_WORK_TEXT,
                probe_url,
                write_tabs_pages,
            )

            work_path, other_path = write_tabs_pages(
                root / "data" / "browser_probe",
                stamp=str(int(time.time())))
            plans["browser_tabs"] = (
                lambda: browser_tabs_plan(
                    probe_url(work_path), TABS_WORK_TEXT,
                    probe_url(other_path), TABS_OTHER_TEXT))

        from neuro.persona.model import PersonaState

        persona = PersonaState()

        vision_viewer = None
        vision_mode = ("overlay" if args.vision_overlay
                       else "live" if args.vision_live else None)
        if vision_mode == "overlay":
            from neuro.body.viewer import VisionOverlay

            vision_viewer = VisionOverlay(
                title=f"Neuro eyes — {args.scenario}")
        elif vision_mode == "live":
            from neuro.body.viewer import VisionViewer

            vision_viewer = VisionViewer(
                title=f"Neuro eyes — {args.scenario}")
        if vision_viewer is not None:
            if not vision_viewer.open_now(timeout_s=15.0):
                print(json.dumps({
                    "event": "VisionViewerUnavailable",
                    "mode": vision_mode,
                    "reason": ("window did not open within 15s"
                               if vision_mode == "live" else
                               "overlay refused: capture exclusion "
                               "unsupported or window failed to open"),
                }, ensure_ascii=False))
                vision_viewer = None
            else:
                # Окно обязано нарисоваться ДО старта: выскочившее
                # посреди прогона окно крадёт фокус, и нажатия клавиш
                # уходят в наблюдение вместо адресной строки.
                if vision_mode == "overlay":
                    input(
                        "\nОверлей «глаза Нейро» готов: рамки будут "
                        "рисоваться прямо поверх окна приложения, и "
                        "видеть их будешь только ты — снимки Нейро их "
                        "не содержат. Нажми Enter, чтобы стартовать "
                        "сценарий.\n")
                else:
                    input(
                        "\nОкно «глаза Нейро» открыто. Поставь его СБОКУ "
                        "(не поверх окна приложения) и нажми Enter — "
                        "сценарий стартует после этого.\n")

        avatar_bridge = None
        if args.avatar:
            from neuro.avatar.bridge import AvatarBridge
            from neuro.avatar.vtube_studio import VtubeStudioClient

            avatar_bridge = AvatarBridge(
                VtubeStudioClient(vts_url, token_path=token_path),
                bus=runtime.bus,
                emit=runtime.emit,
                emotion_state=(
                    (lambda: runtime.emotion_engine.state)
                    if runtime.emotion_engine is not None else None),
            )

        async def run_it(ctx):
            if args.chat:
                from neuro.cognition.local_llm import (
                    LOCAL_CHAT_MODEL,
                    LmStudio,
                    local_client,
                )
                from neuro.scenarios import chat as chat_scenario

                return await chat_scenario.run(
                    ctx, client=local_client(LOCAL_CHAT_MODEL),
                    lm=LmStudio(gpu_offload=args.gpu,
                                model=LOCAL_CHAT_MODEL),
                    identity=runtime.state.identity,
                    settle=runtime.bus.drain)
            if args.task:
                from neuro.cognition.local_llm import LmStudio, local_client
                from neuro.scenarios import task as task_scenario

                return await task_scenario.run(
                    ctx, goal=args.task, client=local_client(),
                    lm=LmStudio(gpu_offload=args.gpu),
                    emit=runtime.log.append,
                    plan_only=args.plan_only,
                    keep_model_minutes=args.keep_model,
                    eyes=eyes, display_reader=display_reader,
                    emotion_engine=runtime.emotion_engine,
                    thoughts_path=root / "data" / "public_thoughts.txt",
                    persona=persona)
            if args.scenario == "calculator":
                from neuro.scenarios import calculator

                return await calculator.run(
                    ctx, eyes=eyes, display_reader=display_reader,
                    memory=memory_store,
                    emotion_engine=runtime.emotion_engine,
                    angle=args.angle,
                    thoughts_path=root / "data" / "public_thoughts.txt",
                    persona=persona)
            return await run_plan(
                ctx, plans[args.scenario](), HANDLERS,
                eyes=eyes, display_reader=display_reader,
                memory=memory_store,
                emotion_engine=runtime.emotion_engine,
                thoughts_path=root / "data" / "public_thoughts.txt",
                persona=persona, vision_viewer=vision_viewer)

        async def scenario_fn(ctx):
            cancelled = False
            resume_index = 0
            avatar_started = False
            if args.resume:
                # state.restore (snapshot + replay) уже отработал в boot:
                # прогресс PlanPaused читается здесь, не раньше.
                focus = runtime.state.focus or {}
                if (focus.get("plan") == args.scenario
                        and focus.get("status") == "paused"):
                    resume_index = int(focus.get("resume_index") or 0)
                    print(json.dumps({
                        "event": "PlanResumeRequested",
                        "plan": args.scenario,
                        "resume_step": focus.get("resume_step"),
                        "resume_index": resume_index,
                    }, ensure_ascii=False))
            try:
                if avatar_bridge is not None:
                    try:
                        await avatar_bridge.start()
                    except Exception as exc:
                        # Мост — орган, не судья; но человек явно просил
                        # аватар: молча работать без него нечестно.
                        print(json.dumps({
                            "event": "AvatarUnavailable",
                            "error": str(exc)[:200],
                        }, ensure_ascii=False))
                        await avatar_bridge.stop()
                        from neuro.scenarios.base import ScenarioError

                        raise ScenarioError(
                            f"avatar unavailable: {exc}") from None
                    avatar_started = True
                return await run_it(ctx)
            except asyncio.CancelledError:
                cancelled = True
                raise
            finally:
                if avatar_started:
                    await avatar_bridge.stop()
                # Отчёт зовёт debug_state (Tesseract-подпроцесс): на
                # Ctrl+C он блокировал выход и оставлял raw traceback.
                if eyes == "vision" and not cancelled:
                    await ctx.emit_event(
                        "VisualTargetFinderReport",
                        observations=finder.observations,
                        window_debug=finder.debug_state(),
                        uia_required=False,
                        action_resolver="win32-only",
                    )

        runtime._scenario_hook = (
            scenario_fn, finder,
            args.scenario or ("chat" if args.chat else "task"))
        runtime._body_factory = factory

    try:
        asyncio.run(_amain(runtime))
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        from neuro.core.identity import IdentityValidationError
        if isinstance(exc, IdentityValidationError):
            print(f'{{"event":"IdentityRejected","error":"{exc}"}}')
            return 2
        try:
            from neuro.scenarios.base import ScenarioError, ScenarioPreempted
        except ImportError:
            raise
        if isinstance(exc, ScenarioPreempted):
            print('{"event":"ScenarioPreempted"}')
            return 0
        if isinstance(exc, ScenarioError):
            print(f'{{"event":"ScenarioFailed","error":"{exc}"}}')
            return 2
        try:
            from neuro.body.visual_locator import VisualTargetFinderError
        except ImportError:
            raise
        if isinstance(exc, VisualTargetFinderError):
            # Оборонка: после обёрток в сценарии путь редкий, но raw
            # traceback вместо JSON-события недопустим (кейс 2026-11-16).
            print(f'{{"event":"ScenarioFailed","error":"{exc}"}}')
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())