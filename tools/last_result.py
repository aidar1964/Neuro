"""Итог последнего прогона одной строкой."""
import json
from pathlib import Path

lines = Path("data/event_log/events.jsonl").read_text(
    encoding="utf-8").splitlines()[-60:]
evs = [json.loads(l) for l in lines if l]
watch = ("ScenarioCompleted", "ScenarioFailed", "reset_2nd", "reset_hyp",
         "open_nav", "switch_scientific", "AngleUnitFixed", "clear_display")
seen = [f"{e['type']}:{e['payload'].get('step', e['payload'].get('state', ''))}"
        if isinstance(e.get("payload"), dict) else e["type"]
        for e in evs if e["type"] in watch]
print(" | ".join(seen[-8:]) or "ничего значимого не найдено")