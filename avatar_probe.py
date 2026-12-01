"""Одноразовый пробник: какие параметры Хиёри реально двигают лицом.

Не часть проекта — диагностический скрипт живого разбора 2026-11-28.
Каждый параметр включается на 2 секунды отдельно; создателю нужно
смотреть и говорить, что видит (а что — нет).
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, ".")

from neuro.avatar.vtube_studio import VtubeStudioClient

# ВАЖНО: тот же путь токена, что у живого --chat — проверяем ЕГО путь.
TOKEN_PATH = Path("data/avatar/vtube_studio_token.json").resolve()

STEPS = [
    ("ШАГ 1: УЛЫБКА (MouthSmile 1.0)", {"MouthSmile": 1.0}),
    ("ШАГ 2: РОТ ОТКРЫТ (MouthOpen 1.0)", {"MouthOpen": 1.0}),
    ("ШАГ 3: ГОЛОС (VoiceVolume 1.0) — лип-синк?",
     {"VoiceVolume": 1.0}),
    ("ШАГ 4: ПРИЩУР (EyeOpen 0.15)", {"EyeOpenLeft": 0.15,
                                      "EyeOpenRight": 0.15}),
    ("ШАГ 5: ЗЛОСТЬ (FaceAngry 1.0)", {"FaceAngry": 1.0}),
    ("ШАГ 6: БРОВИ ВВЕРХ (BrowY 1.0)", {"BrowLeftY": 1.0,
                                        "BrowRightY": 1.0}),
    ("ШАГ 7: УДИВЛЕНИЕ ВСЁ СРАЗУ (рот+брови+глаза)",
     {"MouthOpen": 1.0, "BrowLeftY": 1.0, "BrowRightY": 1.0,
      "EyeOpenLeft": 1.0, "EyeOpenRight": 1.0}),
]

NEUTRAL = {"MouthSmile": 0.0, "MouthOpen": 0.0, "BrowLeftY": 0.0,
           "BrowRightY": 0.0, "EyeOpenLeft": 1.0, "EyeOpenRight": 1.0,
           "FaceAngry": 0.0, "VoiceVolume": 0.0}


async def main() -> None:
    client = VtubeStudioClient(token_path=TOKEN_PATH)
    await client.connect()
    try:
        auth = await client.authenticate()
        info = await client.input_parameters()
        print(json.dumps({
            "token": "новый (был попап)" if auth.token_created
                     else "старый из файла (как у --chat)",
            "model": info.get("modelName"),
            "vts": auth.vts_version,
        }, ensure_ascii=False), flush=True)
        print(json.dumps({"step": "connected"}, ensure_ascii=False),
              flush=True)
        for label, frame in STEPS:
            print(json.dumps({"step": label,
                              "note": "СМОТРИ НА ЛИЦО 2 секунды"},
                             ensure_ascii=False), flush=True)
            for _ in range(10):
                await client.inject_parameters(frame)
                await asyncio.sleep(0.2)
            await client.inject_parameters(NEUTRAL)
            await asyncio.sleep(0.6)
        print(json.dumps({"step": "done"}, ensure_ascii=False))
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
