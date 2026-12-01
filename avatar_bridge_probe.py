"""Одноразовый пробник моста: тот же AvatarBridge, что в --chat, но без
языковой модели. Команда joy → пауза → команда surprise; печатает
кадры, которые мост шлёт. Создателю — смотреть на лицо.
"""
import asyncio
import json
import sys

sys.path.insert(0, ".")

from pathlib import Path

from neuro.avatar.bridge import AvatarBridge
from neuro.avatar.vtube_studio import VtubeStudioClient
from neuro.core.events import EventBus, new_event

TOKEN = Path("data/avatar/vtube_studio_token.json").resolve()
URL = "ws://127.0.0.1:3431"


async def main() -> None:
    client = VtubeStudioClient(URL, token_path=TOKEN)
    bus = EventBus()
    bus_task = asyncio.create_task(bus.run())
    await asyncio.sleep(0)
    emitted: list = []

    async def emit(event) -> None:
        emitted.append(event)

    bridge = AvatarBridge(client, bus=bus, emit=emit,
                          tick_s=0.25, transition_s=0.35)
    await bridge.start()
    print("connected — мост жив, смотри на лицо", flush=True)

    await bus.publish(new_event(
        "AvatarMoodCommand", payload={"mood": "joy"}))
    await asyncio.sleep(2.5)
    print(json.dumps({
        "после joy": "кадр",
        "frame": bridge._frame,
        "mood": bridge._controller.mood.value,
    }, ensure_ascii=False), flush=True)

    await bus.publish(new_event(
        "AvatarMoodCommand", payload={"mood": "surprise"}))
    await asyncio.sleep(2.5)
    print(json.dumps({
        "после surprise": "кадр",
        "frame": bridge._frame,
        "mood": bridge._controller.mood.value,
    }, ensure_ascii=False), flush=True)

    await bridge.stop()
    bus.stop()
    await bus_task
    print("done — весь лог настроений:",
          [(e.type, e.payload) for e in emitted if
           e.type in ("AvatarMoodChanged", "AvatarWarning",
                      "AvatarDisconnected")], flush=True)


if __name__ == "__main__":
    asyncio.run(main())
