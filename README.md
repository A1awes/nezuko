<div align="center">

![header](https://capsule-render.vercel.app/api?type=waving&height=180&section=header&text=Nezuko&fontSize=52&fontColor=1e1e2e&fontAlignY=35&desc=sleeps%20in%20a%20box%20%C2%B7%20wakes%20when%20needed&descSize=16&descAlignY=55&descColor=313244&animation=fadeIn&color=0:f5c2e7,50:cba6f7,100:b4befe)

![typing](https://readme-typing-svg.demolab.com?font=Fira+Code&weight=400&size=20&duration=4500&pause=2500&color=F5C2E7&center=true&vCenter=true&width=700&height=40&lines=%D0%A1%D0%BF%D0%B8%D1%82%20%D0%B2%20%D0%BA%D0%BE%D1%80%D0%BE%D0%B1%D0%BA%D0%B5%20%C2%B7%20%D0%BF%D1%80%D0%BE%D1%81%D1%8B%D0%BF%D0%B0%D0%B5%D1%82%D1%81%D1%8F%2C%20%D0%BA%D0%BE%D0%B3%D0%B4%D0%B0%20%D0%BD%D1%83%D0%B6%D0%BD%D0%B0%3B%D0%92%D1%8B%20%D1%81%D0%BC%D0%BE%D1%82%D1%80%D0%B8%D1%82%D0%B5%20%D0%BA%D0%B8%D0%BD%D0%BE%20%E2%80%94%20%D0%9D%D0%B5%D0%B7%D1%83%D0%BA%D0%BE%20%D1%81%D0%BC%D0%BE%D1%82%D1%80%D0%B8%D1%82%20%D0%B7%D0%B0%20%D0%B2%D0%B0%D1%81%3B%D0%BC%D0%B5%D0%B6%D0%B4%D1%83%20%D0%BF%D1%80%D0%BE%D0%B2%D0%B5%D1%80%D0%BA%D0%B0%D0%BC%D0%B8%20%E2%80%94%200%20%D0%9C%D0%91%20%D0%B2%20%D0%BF%D0%B0%D0%BC%D1%8F%D1%82%D0%B8%3B%D0%B2%D1%81%D1%91%20%D0%BB%D0%BE%D0%BA%D0%B0%D0%BB%D1%8C%D0%BD%D0%BE%3A%20%D1%81%D0%BA%D1%80%D0%B8%D0%BD%D1%88%D0%BE%D1%82%D1%8B%20%D0%BD%D0%B5%20%D0%BF%D0%BE%D0%BA%D0%B8%D0%B4%D0%B0%D1%8E%D1%82%20%D0%9F%D0%9A)

[![CI](https://github.com/A1awes/nezuko/actions/workflows/ci.yml/badge.svg)](https://github.com/A1awes/nezuko/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.10+-89b4fa?style=flat-square&logo=python&logoColor=1e1e2e)
![Windows](https://img.shields.io/badge/Windows-10_%2F_11-cba6f7?style=flat-square)
![LM Studio](https://img.shields.io/badge/LM_Studio-Qwen3--VL--4B-94e2d5?style=flat-square)
![Nezuko mode](https://img.shields.io/badge/nezuko-sleeping%20in%20a%20box-f5c2e7?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-f5c2e7?style=flat-square)
![PRs](https://img.shields.io/badge/PRs-welcome-b4befe?style=flat-square)

</div>

> 🎋 **Вы смотрите кино. Незуко смотрит за вас.**

**Nezuko** · 禰豆子 — локальный автокликер проверки «Вы ещё смотрите?» для видеоплееров и стриминговых сайтов.

Работает полностью локально: когда картинка на экране замерла, скриншот уходит
в локальную нейросеть **Qwen3-VL** через **LM Studio** — она находит кнопку с нужным
числом, бот кликает, проверяет, что видео пошло дальше, и сразу выгружает модель обратно в 0 МБ.
Никаких облаков и платных API.

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {'primaryColor': '#313244', 'primaryTextColor': '#cdd6f4', 'primaryBorderColor': '#cba6f7', 'lineColor': '#cba6f7', 'tertiaryColor': '#1e1e2e', 'edgeLabelBackground': '#313244', 'fontFamily': 'monospace'}}}%%
flowchart LR
    A[🖥️ Экран] --> B{Картинка движется?}
    B -- да --> C[🎋 Незуко спит в коробке · 0 МБ]
    B -- нет --> D[🧠 Qwen3-VL просыпается]
    D --> E{Окно найдено?}
    E -- нет --> C
    E -- да --> F[🖱️ Клик по нужной кнопке]
    F --> G{Видео пошло?}
    G -- да --> C
    G -- нет --> D
```

<details open>
<summary>✨ <b>Возможности</b></summary>

<br>

- 🖥️ Любое число мониторов + DPI-масштабирование Windows — координаты клика корректные
- 🧠 Полностью локально — скриншоты не покидают ПК (`debug_clicks/` уже добавлена в `.gitignore`)
- 🎋 Модель спит в коробке (0 МБ) и просыпается только когда экран замер
- 🔁 Повторная попытка клика и проверка, что видео реально пошло дальше
- 📸 Debug-скриншоты с рамкой и точкой клика (автоочистка, хранятся последние 30)
- 🎯 Не привязан к вёрстке конкретного сайта — заточен под проверки с выбором числа (простые попапы с одной кнопкой «Продолжить» без чисел может проигнорировать; при необходимости промпт правится в начале `nezuko.py`)

</details>

<details>
<summary>🎋 <b>Почему Nezuko?</b></summary>

<br>

Незуко из «Клинка, рассекающего демонов» живёт в деревянной коробке:
спит, пока не нужна → просыпается, защищает → возвращается в коробку.
Это один в один цикл работы бота:

| Незуко | Бот |
|---|---|
| 😴 спит в коробке | модель выгружена · 0 МБ памяти |
| 🌅 просыпается, когда нужна | JIT-загрузка, когда экран замер |
| 🛡️ защищает | кликает по нужной кнопке |
| 📦 возвращается в коробку | `AUTO_UNLOAD` после проверки |

Вы — Тандзиро: смотрите кино и спокойно идёте дальше.
Коробка за спиной делает свою работу.

<sub>Имя — фанатский оммаж. Проект не связан с правообладателями «Клинка».</sub>

</details>

<details>
<summary>🛠 <b>Установка и настройка · пошагово</b> <i>(нажми, чтобы раскрыть)</i></summary>

<br>

### Шаг 1. Python

1. Скачайте Python с [python.org](https://www.python.org/downloads/) (3.10+).
2. При установке **обязательно** отметьте `Add python.exe to PATH`.
3. Проверка: `python --version` в `cmd`.

### Шаг 2. LM Studio

1. Установщик с [lmstudio.ai](https://lmstudio.ai/) → **Download for Windows**.
2. Онбординг/регистрацию можно пропустить — для локального сервера аккаунт не нужен.
3. Если LM Studio стояла давно — **обновите**: поддержка Qwen3-VL появилась осенью 2025.

### Шаг 3. Скачиваем нейросеть 🧠

Модель: **Qwen3-VL-4B-Instruct** от lmstudio-community.
👉 **https://huggingface.co/lmstudio-community/Qwen3-VL-4B-Instruct-GGUF**

1. Вкладка **Discover** 🔍 → в поиск вставьте:
   ```
   lmstudio-community/Qwen3-VL-4B-Instruct-GGUF
   ```
   (полная ссылка с Hugging Face тоже работает)
2. Выберите карточку от `lmstudio-community`, убедитесь в метке **Vision** 👁.
3. Скачайте квант:

   | Файл | Вес ~ | Кому брать |
   |---|---|---|
   | `Q4_K_M` | 2.5 ГБ | ⭐ рекомендуется — оптимум |
   | `Q5_K_M` | 2.9 ГБ | 8+ ГБ RAM/VRAM — точнее читает цифры |
   | `Q6_K` | 3.3 ГБ | максимум качества для 4B |
   | `Q2_K` / `Q3_K` | 1–2 ГБ | ❌ промахи по координатам |

4. LM Studio сама докачает `mmproj` (vision-энкодер) — не удаляйте его.
5. Проверьте модель во вкладке **My Models** 📁.

> 💡 Поиск не находит? Скачайте `Q4_K_M` и `mmproj` вручную по ссылке выше в папку
> `%USERPROFILE%\.lmstudio\models\lmstudio-community\Qwen3-VL-4B-Instruct-GGUF\`

### Шаг 4. Включаем сервер ⚙️

Вкладка **Developer** (`</>`) → **Status: Running** → настройки:

| Настройка | Значение | Зачем |
|---|---|---|
| **Server Port** | `1235` | бот стучится сюда ⚠️ |
| **Just-In-Time (JIT) model loading** | ✅ ВКЛ | сервер сам грузит модель по запросу |
| **Auto-unload / TTL** | не трогать | бот сам выгружает модель при `AUTO_UNLOAD=True` |
| **Serve on Local Network** | ❌ ВЫКЛ | наружу сервер не открываем |
| **Enable CORS** | ❌ ВЫКЛ | не нужно |

> [!IMPORTANT]
> По умолчанию LM Studio использует порт **1234**, а бот ждёт **1235**.
> Либо поменяйте порт на `1235`, либо исправьте `BASE_HOST` в `nezuko.py`.
> Главное — чтобы совпадало.

Модель вручную грузить **не нужно** — JIT всё сделает сам.
Опционально: My Models → ⚙️ → **GPU Offload** на максимум (ответ 2–5 сек вместо 10–30).

<details>
<summary>🌙 <b>Фоновый режим: убрать LM Studio с глаз</b></summary>

<br>

Держать окно LM Studio открытым не нужно.

**Вариант 1 — в трей (проще всего):**
1. LM Studio → настройки (**Ctrl + ,**) → включите **«Run the LLM server on login»**.
2. Закройте окно крестиком — приложение свернётся в трей, сервер продолжит работать.
3. Сервер будет сам подниматься при входе в Windows.

**Вариант 2 — вообще без GUI (llmster):**
```powershell
irm https://lmstudio.ai/install.ps1 | iex
lms daemon up
lms server start --port 1235
```
JIT-загрузка и авто-выгрузка работают так же — бот менять не нужно.

</details>

### Шаг 5. Проверяем сервер ✅

Откройте в браузере `http://localhost:1235/v1/models` —
должен показаться JSON с `qwen3-vl-4b-instruct`. Видите JSON — всё правильно.

### Шаг 6. Устанавливаем бота

```bash
git clone https://github.com/A1awes/nezuko.git
cd nezuko
pip install -r requirements.txt
```

### Шаг 7. Запуск и первый тест 🎬

1. Двойной клик по `start.bat` (или `python nezuko.py`).
2. `Подключено к LM Studio` — связь есть. Выберите мониторы (номера через запятую) или Enter (все).
3. **Тест без попапа:** поставьте видео на паузу (лучше в полном экране, чтобы посторонние анимации сайта не сбивали датчик движения). Через минуту появится:
   ```
   [21:08:43] [M1] ◆ Экран замер — проверяю через ИИ...
   [21:08:49] [M1] ◆ Ответ за 5.82 сек: {'found': False}
   [21:08:50] ▣ Модель 'qwen3-vl-4b-instruct' выгружена из памяти.
   ```
   Цепочка работает. Первая проверка дольше — модель грузится с диска.
4. Остановка — `Ctrl+C` или мышь в левый верхний угол экрана (failsafe остановит бота и выгрузит модель).

</details>

<details>
<summary>🎛 <b>Настройки бота</b></summary>

<br>

Все параметры — в начале `nezuko.py`:

| Параметр | По умолчанию | Описание |
|---|---|---|
| `MODEL_ID` | `qwen3-vl-4b-instruct` | имя модели в LM Studio |
| `BASE_HOST` | `http://localhost:1235` | адрес сервера |
| `CHECK_INTERVAL` | `60` | пауза между проверками экрана, сек (для ночного просмотра удобно ставить `300`) |
| `MOTION_SAMPLE_SECONDS` | `3` | окно сравнения кадров на движение, сек |
| `RECHECK_FALSE_INTERVAL` | `900` | перепроверка статичного кадра после `False`, сек |
| `MAX_CLICK_ATTEMPTS` | `2` | максимум попыток клика подряд, если экран остался замершим |
| `AUTO_UNLOAD` | `True` | выгрузка в 0 МБ — «вернуться в коробку» (`False` = модель остаётся в памяти и отвечает быстрее) |
| `SAVE_DEBUG_SCREENSHOTS` | `True` | сохранять скриншоты с точкой клика в `debug_clicks/` |
| `MAX_DEBUG_FILES` | `30` | сколько последних скриншотов хранить |

</details>

<details>
<summary>🧠 <b>Почему именно Qwen3-VL-4B</b></summary>

<br>

Для этой задачи важен не «общий ум» модели, а навык **GUI-grounding** —
умение точно отдать координаты элемента на скриншоте:

- Qwen3-VL обучена на GUI-агентных задачах
- нативно работает в относительной шкале **0–1000** — независимо от разрешения экрана
- сильный мультиязычный OCR, русский в том числе
- 4B — sweet spot; хотите легче — `Qwen3-VL-2B`, надёжнее — `Qwen3-VL-8B`
  (меняется только `MODEL_ID`)

Gemma-3-4B при том же весе для кликов хуже: она не обучена отдавать bbox.

</details>

<details>
<summary>📸 <b>Отладка и приватность</b></summary>

<br>

- Бот кликнул не туда? Откройте `debug_clicks/`: там лежат скриншоты с зелёной рамкой (что увидела модель) и красным крестом (куда кликнул бот).
- Все скриншоты остаются только локально на вашем диске. Папка `debug_clicks/` внесена в `.gitignore`, чтобы снимки экрана случайно не попали в git.
- Чтобы полностью отключить сохранение снимков, поставьте `SAVE_DEBUG_SCREENSHOTS = False`.

</details>

<details>
<summary>❓ <b>Частые проблемы</b></summary>

<br>

| Симптом | Причина | Решение |
|---|---|---|
| `LM Studio не отвечает` при старте | сервер не запущен / не тот порт | Developer → Running; порт `1235` или поправьте `BASE_HOST` |
| `Модель не найдена` | не скачана / имя отличается | My Models → точный id в `MODEL_ID` |
| Ошибка загрузки модели | старая LM Studio | обновите до последней версии |
| Первая проверка 20–60 сек | JIT грузит модель с диска | нормально; хотите быстрее — `AUTO_UNLOAD=False` |
| Бот остановился с сообщением `Failsafe` | курсор оставили в левом верхнем углу экрана | не прячьте курсор в самый угол основного монитора |
| Клики промахиваются | модель ошиблась | проверьте `debug_clicks/`; возьмите квант Q5/Q6; увеличьте разрешение в `encode_image` до 1600–1920 |
| `python` не команда | нет PATH | переустановите Python с галочкой PATH |

</details>

<details>
<summary>🎋 <i>коробка</i> · не будить</summary>

<br>

<details>
<summary>🌿 тише…</summary>

<br>

<details>
<summary>🫧 она спит</summary>

<br>

```
   ┌───────────┐
   │  z  Z  z  │
   │  ( -.- )  │   модель спит · 0 МБ
   │  / 🎋 \   │
   └───────────┘
```

тихо. Незуко в коробке. экран под присмотром. можно выдохнуть.

🏆 *достижение: вы заглянули в коробку и не разбудили её*

</details>
</details>
</details>

> [!NOTE]
> Проект сделан в личных/учебных целях. Автоматизация подобных проверок может
> нарушать условия использования отдельных сервисов — используйте на свой риск.
> Проект **не** предназначен для обхода CAPTCHA, защищающих аккаунты и вход.

**Лицензия:** [MIT](LICENSE)

<div align="center"><sub>сделано с ☕ и локальной нейросетью · 🎋 скриншоты никуда не уходят</sub></div>
