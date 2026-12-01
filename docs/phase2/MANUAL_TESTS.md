# Ручное тестирование Phase 2 — инструкция

Всё, что можно запустить руками и посмотреть глазами. Команды выполняются
из корня проекта в PowerShell; venv активируется `.venv\Scripts\Activate.ps1`
или полный путь `.\.venv\Scripts\python.exe`.

Порядок от безопасного к живому: датасет и бенчмарки ничего не трогают;
`read_calculator_display` только читает экран; live-сценарии двигают
мышью и печатают — во время прогона не трогать компьютер (~1–2 мин).

## 1. Разметка кадров (безопасно)

Оверлей с подписанными bbox + зум-лист для сверки:

```powershell
.\.venv\Scripts\python.exe -m tools.target_artifacts overlay docs\phase2\dataset\base_closed_disp0_20261003_01.png --aids degButton,Header,equalButton
```

Открой `base_closed_disp0_20261003_01_targets_sheet.png` — на каждом
зуме красный прямоугольник должен точно накрывать элемент. Записать
подтверждённое в JSON кадра: `... mark <png> --aids degButton,Header`.

Пересрезать кропы кнопок + манифест:

```powershell
.\.venv\Scripts\python.exe -m tools.target_artifacts crops (Get-ChildItem docs\phase2\dataset\*.png | Where-Object { Test-Path ($_ -replace '\.png$','.json') }).FullName
```

Ожидание: `OK: 905 crops from 34 frames` + свежий
`docs\phase2\dataset\crops\manifest.json`.

## 2. OCR-бенчмарки (безопасно, ~1 мин)

Кнопочные кропы через Tesseract:

```powershell
.\.venv\Scripts\python.exe -m tools.benchmark_button_ocr
```

Ожидание: `464/741 exact`, `129/741 glyph-found`, `blank-excluded=28`.
Итог — `tesseract_button_benchmark.json`; смотри
`tesseract_button_failures.png`: там все промахи с «expected/got».
Цифры, `Header`, `cos` — 1.00; одиночные символы (`=`, `,`, `π`, `2nd`)
— 0.00 (для них есть CV-детекторы, п. 4).

Экранная локализация текста (PSM 11, TSV):

```powershell
.\.venv\Scripts\python.exe -m tools.benchmark_screen_ocr
```

Ожидание: `13/18 found`, 2 ложных матча — известная слабость OCR как
локатора.

## 3. CV-детекторы (безопасно)

```powershell
.\.venv\Scripts\python.exe -m tools.benchmark_icon_cv     # гамбургер: 34/34
.\.venv\Scripts\python.exe -m tools.benchmark_equals_cv   # синяя =: 33/34 (1 осознанный пропуск — перекрыта панелью задач)
.\.venv\Scripts\python.exe -m tools.benchmark_toggle_cv   # 2nd/hyp: 10/10, 0 FP
```

Каждый печатает сводку по масштабам; полные отчёты — соответствующие
`*_cv_benchmark.json`. Hard-negative кадры (VS Code, Проводник, Edge)
включены в equals-бенчмарк: 0 ложных кандидатов.

## 4. Живое чтение дисплея (только читает)

Открой Калькулятор (обычный режим достаточен), затем:

```powershell
.\.venv\Scripts\python.exe -m tools.read_calculator_display
```

Печатает `OCR='...'` с тем, что видно на дисплее. Ничего не нажимает.

## 5. Live-сценарий (двигает мышь и печатает!)

Калькулятор можно закрыть — сценарий сам найдёт его через Win-поиск.
Во время прогона не двигай мышь. Три режима глаз:

```powershell
# UIA-локатор + UIA-чтение (базовый путь Phase 1)
.\.venv\Scripts\python.exe -m neuro --scenario calculator --eyes uia

# UIA-локатор + Tesseract читает дисплей (гибрид Phase 2)
.\.venv\Scripts\python.exe -m neuro --scenario calculator --eyes ocr

# Полностью без UIA: пиксельные детекторы находят цели (экзамен Phase 2)
.\.venv\Scripts\python.exe -m neuro --scenario calculator --eyes vision
```

# Вторая задача планера (Phase 3): открыть Блокнот и набрать текст
.\.venv\Scripts\python.exe -m neuro --scenario notepad --eyes vision

# Посчитать 2+2*2 (порядок операций; судья = 6)
.\.venv\Scripts\python.exe -m neuro --scenario calculator_expression --eyes vision

# Заменить текст в Блокноте (ctrl+a -> delete -> заново; recovery-цепочка)
.\.venv\Scripts\python.exe -m neuro --scenario notepad_note --eyes vision

# Браузер: навигация на локальную страницу (сеть не нужна)
.\.venv\Scripts\python.exe -m neuro --scenario browser

# Браузер: найти кнопку глазами и нажать (результат виден только после клика)
.\.venv\Scripts\python.exe -m neuro --scenario browser_action

# Браузер: кнопка после каждого клика переезжает, 5 раундов
.\.venv\Scripts\python.exe -m neuro --scenario browser_moving

# Тот же сценарий с цветом/размером кнопки (проверка «зрения»)
.\.venv\Scripts\python.exe -m neuro --scenario browser_moving --button-color yellow
.\.venv\Scripts\python.exe -m neuro --scenario browser_moving --button-scale 0.5

# Ложные срабатывания: рядом с целью стоят похожие надписи
.\.venv\Scripts\python.exe -m neuro --scenario browser_decoy

# Кнопки нет вообще: правильный ответ — «не найдено», клика быть не должно
.\.venv\Scripts\python.exe -m neuro --scenario browser_decoy --without-target

# LLM-задача: цель своими словами — модель сама составит чек-лист.
# Сначала положи ключ в data\llm_key.txt (одна строка) или задай ZAI_API_KEY:
.\.venv\Scripts\python.exe -m neuro --task "открой калькулятор и посчитай 2+2" --eyes vision

Что смотреть в консоли: `VisionModeSelected` (какие глаза выбраны,
`uia_required`), пошаговые события `*_step`, в конце `ScenarioCompleted`
с `result ≈ 0.766044443118978` (= cos 40°). Лог прогона — в
`data\event_log\*.jsonl`; найти свои события: последние по `id`.

Падения с 2026-11-16 попадают в лог как `ScenarioFailed` (или
`ScenarioPreempted` при прерывании P0) — консоль печатает
`{"event":"ScenarioFailed",...}` вместо traceback. Известная геометрия:
на развёрнутом окне vision зелёный; оконное окно + одинокий `0` на
старте раньше роняло прогон (OCR не видел ноль) — исправлено добором
PSM 10, но оконные состояния остаются приоритетом проверки (шаг 7).

Ожидание по режимам: `uia` и `ocr` — зелёные; `vision` — первый
экзамен пройден 2026-10-04 (прямой путь), но это один сценарий на одном
состоянии стола — если что-то пойдёт не так (перекрытое окно, не-Scientific
режим), падение полезно как новый тест-кейс, лог сохрани.

## 6. Матрица состояний no-UIA экзамена (шаг 7)

Каждая строка — один прогон `--eyes vision` с ручной подготовкой
калькулятора ДО запуска (сценарий сам найдёт окно через Win-поиск;
подготовь состояние у того экземпляра, который будет foreground).
Критерий строки — `ScenarioCompleted` в конце прогона; характерные
события — что искать в логе.

| # | Состояние | Подготовка руками | Ожидаемые события | Результат |
|---|---|---|---|---|
| 1 | Развёрнутое окно, DEG, Scientific, журнал заполнен | — | ScenarioCompleted | ✅ 2026-11-16 |
| 2 | Оконное ~1136×676, DEG, Scientific, журнал заполнен | свернуть в окно | ScenarioCompleted | ✅ 2026-11-16 |
| 3 | Оконное другого размера (~800×600 или ~1400×900) | изменить размер окна, **целиком на мониторе** | ScenarioCompleted (если окно свисало за край — WindowOnScreenAdjusted со сдвигом) | ✅ 2026-11-18 (прогон 4062: WindowOnScreenAdjusted + ScenarioCompleted) |
| 4 | Режим «Обычный» | переключить в Обычный | open_nav, switch_scientific, ScenarioCompleted | ✅ 2026-11-18: прогон 3619 (Обычный) и прогон 4099 — БОНУС из «Вычисление даты» (нет ни пада, ни тригонометрии; сценарий переключил режим до стабилизации дисплея) |
| 5 | RAD-режим | переключить единицу на радианы у ТОГО окна, которое останется foreground | AngleUnitTrace RAD→…→DEG, reset_angle_unit, ScenarioCompleted | ✅ 2026-11-18 (прогон 4018: RAD→GRAD→DEG двумя кликами, ScenarioCompleted) |
| 6 | Два калькулятора (зомби сзади) | открыть второй экземпляр позади | ExistingWindowFocused + ScenarioCompleted по верхнему окну | ✅ 2026-11-18 (прогон 4146: верхний в RAD — автоправка RAD→GRAD→DEG, ScenarioCompleted) |

Важно (2026-11-18, исправлено): при открытом калькуляторе сценарий
больше НЕ запускает новый экземпляр через Win Search — он фокусирует
существующее окно (верхнее видимое, событие `ExistingWindowFocused`).
Раньше Search создавал новый экземпляр, а единица угла умирает вместе
с экземпляром (эмпирика Phase 1) — предустановка RAD терялась, и все
прогоны показывали DEG. Теперь предустановку делай на окне, которое
останется наверху, и сценарий отработает в нём.

Примечания: строка 4 идёт путём «гамбургер → Инженерный» (пиксельный
детектор иконки + слово «Инженерный») — если промахнётся, сними дамп
`debug_display_crop`. Строка 5: сценарий кликает видимую вкладку единицы
до появления DEG (гипотеза цикла RAD→GRAD→DEG, проверяется перечитыванием);
если после 3 кликов не DEG — явный `ScenarioFailed` (это тоже полезный
результат: пришли его мне). Негативы для чужих окон:

```powershell
.\.venv\Scripts\python.exe -m tools.capture_negative --ground-truth "терминал"
```

Фокус ставишь на чужое окно (не Калькулятор — инструмент откажется),
команда снимет full-screen кадр и сразу проверит детектор `=`
(«OK: 0 candidates»). Повтори 5–6 раз для разных окон; потом:

```powershell
.\.venv\Scripts\python.exe -m tools.benchmark_equals_cv
```

— в `hard_negative_summary` `false_positive_rate` должен остаться 0.0
на всём расширенном наборе. ✅ 2026-11-18: 8 кадров (терминал, рабочий
стол, Телеграм веб, Gmail + базовые VS Code/Проводник/Edge),
false_positive_frames=0, candidates=0. Бонус: тулза дважды ПРАВИЛЬНО
отказалась снимать «негатив», когда в foreground был настоящий
калькулятор (страница «калькулятор онлайн» Яндекса и Desmos — веб-научный
калькулятор).

## 7. Тесты

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Ожидание: `218 passed` ~50 c.

## Если что-то сломалось

- `CAPTURE REJECTED` в датасетных командах — state gate: приведи
  калькулятор к запрошенному состоянию (флаги команды подсказывают какие).
- Tesseract не найден — установи в `C:\Program Files\Tesseract-OCR`
  или задай `TESSERACT_CMD`.
- Сценарий упал — не удаляй лог: `ScenarioFailed` в `data\event_log`
  содержит причину, а replay по логу — основной способ отладки (§39.2).
- Vision не видит цель на живом окне — сними дамп глазами файндера
  (read-only, мышь не трогает; сохраняет окно и точный OCR-кроп в
  `data\debug_display\`):
  `.\.venv\Scripts\python.exe -m tools.debug_display_crop`
