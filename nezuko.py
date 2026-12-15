"""
NEZUKO · локальный страж проверки «Вы ещё смотрите?»
══════════════════════════════════════════════════════

Спит в коробке (0 МБ) → просыпается, когда экран замер → смотрит скриншот
локальной vision-моделью Qwen3-VL через LM Studio → кликает нужную кнопку →
возвращается в коробку. Вы смотрите кино — Незуко смотрит за вас.

Конвейер:
  движение? ─да─► сон (ИИ не трогается)
       │нет
       ▼
  скриншот ─► Qwen3-VL ─► окно найдено? ─нет─► сон
                              │да
                              ▼
                    клик ─► видео пошло? ─нет─► повтор ─► выгрузка в 0 МБ

Всё локально: скриншоты не покидают компьютер. Поддержка любого числа
дисплеев (1, 2, 3, …), внешнего config.json, стартового экрана с пресетами
и настройками, а также сборки в один nezuko.exe.
"""

from __future__ import annotations

# ── стандартная библиотека ──────────────────────────────────────────
import base64
import ctypes
import io
import json
import logging
import os
import re
import sys
import time
import urllib.request
from datetime import datetime
from logging.handlers import RotatingFileHandler

# ── сторонние зависимости ───────────────────────────────────────────
import httpx
import mss
import numpy as np
import pyautogui
from openai import APIConnectionError, OpenAI
from PIL import Image, ImageDraw

__version__ = "1.2.7"

# Отключаем встроенную проверку угла экрана в pyautogui, чтобы спрятанный в углу
# курсор не блокировал ночные клики. Выход и меню всегда доступны по Ctrl+C.
pyautogui.FAILSAFE = False


# ════════════════════════════════════════════════════════════════
#  ПУТИ И КОНФИГ · работают одинаково для nezuko.py и nezuko.exe
# ════════════════════════════════════════════════════════════════
def get_app_dir() -> str:
    """Возвращает папку рядом с .exe (в сборке PyInstaller) или с .py."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


APP_DIR = get_app_dir()
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
DEBUG_DIR = os.path.join(APP_DIR, "debug_clicks")
LOG_PATH = os.path.join(APP_DIR, "nezuko.log")

# Жёсткий предел F5 подряд, затем пауза (5 мин) перед новым циклом попыток на случай обрыва интернета
MAX_RELOADS_PER_STUCK = 2
RELOAD_COOLDOWN_SECONDS = 300
FAST_RECHECK_CYCLES = 3

# Допустимое отношение ширины к высоте РЯДА из 4 кнопок капчи в ПИКСЕЛЯХ
# (на реальных скриншотах ≈ 7.2; три кнопки ≈ 6.3; одна кнопка ≈ 1.2).
# Если вёрстка капчи на сайте изменится — подправь эти два числа.
ROW_MIN_ASPECT = 6.6
ROW_MAX_ASPECT = 8.0

DEFAULT_CONFIG: dict = {
    "model_id": "qwen3-vl-4b-instruct",   # точное имя модели в LM Studio
    "base_host": "http://localhost:1235", # адрес локального сервера LM Studio
    "check_interval": 60,                 # пауза между проверками экрана, сек (60 = 1 мин, 300 = 5 мин)
    "motion_sample_seconds": 3,           # окно сравнения кадров на движение, сек
    "recheck_false_interval": 900,        # перепроверка статичного кадра после False, сек (900 = 15 мин)
    "max_click_attempts": 2,              # попыток клика подряд, если экран остался замершим
    "auto_unload": True,                  # True = сразу выгружать модель в 0 МБ после проверки
    "recover_player_errors": True,        # True = восстанавливать упавший плеер (переподключение / выход из полноэкрана)
    "stuck_reload_cycles": 4,             # сколько циклов подряд буферизации/ошибки до F5 и поиска плеера (0 = выкл)
    "auto_fullscreen_after_reload": True, # True = возвращать плеер в полноэкранный режим после F5 и клика по Play
    "fast_recheck_seconds": 15,           # пауза быстрой перепроверки после клика/перезагрузки, сек
    "keep_screen_awake": True,            # True = не давать Windows гасить экран во время наблюдения
    "restore_window_focus": True,         # True = возвращать фокус в прежнее окно после клика (для 2+ мониторов)
    "save_log_file": True,                # True = писать чистый лог в nezuko.log (ротация 1 МБ × 3)
    "save_debug_screenshots": True,       # True = сохранять скриншоты с точкой клика в debug_clicks/
    "max_debug_files": 30,                # сколько последних скриншотов хранить
}

# Метаданные для интерактивного экрана настроек:
# (ключ, название, единица, подсказка при редактировании)
SETTINGS_SPEC: list[tuple[str, str, str, str]] = [
    ("check_interval", "Пауза между проверками", "сек", "раз в сколько секунд проверять экран (60 = 1 мин, 300 = 5 мин)"),
    ("motion_sample_seconds", "Окно проверки движения", "сек", "сколько секунд сравнивать кадры, чтобы понять, что экран замер"),
    ("recheck_false_interval", "Перепроверка статики", "сек", "раз в сколько секунд перепроверять статичный кадр после False"),
    ("max_click_attempts", "Попыток клика подряд", "раз", "сколько раз пробовать кликнуть, если экран остался замершим"),
    ("auto_unload", "Выгрузка модели в 0 МБ", "", "выгружать нейросеть из памяти сразу после проверки"),
    ("recover_player_errors", "Восстановление плеера", "", "анализировать ошибки плеера и нажимать переподключение / выход из полноэкрана"),
    ("stuck_reload_cycles", "Циклов до F5 при сбое", "цикл.", "через сколько циклов буферизации/ошибки обновить страницу (0 = без F5)"),
    ("auto_fullscreen_after_reload", "Полный экран после F5", "", "возвращать плеер в полноэкранный режим после автозапуска"),
    ("fast_recheck_seconds", "Быстрая перепроверка", "сек", "пауза после клика для отлова двойной капчи или спиннера"),
    ("keep_screen_awake", "Не гасить экран Windows", "", "запрещать отключение дисплея на время наблюдения"),
    ("restore_window_focus", "Возвращать фокус окна", "", "возвращать фокус в прежнее окно после клика (удобно с 2+ мониторами)"),
    ("save_log_file", "Запись лога в nezuko.log", "", "сохранять журнал событий в файл рядом с программой"),
    ("save_debug_screenshots", "Debug-скриншоты кликов", "", "сохранять скриншоты с рамкой и точкой клика в debug_clicks/"),
    ("max_debug_files", "Лимит debug-файлов", "шт.", "сколько последних скриншотов хранить (0 = без автоочистки)"),
    ("model_id", "Модель в LM Studio", "", "точное имя модели из вкладки My Models"),
    ("base_host", "Сервер LM Studio", "", "адрес и порт сервера (напр. http://localhost:1235)"),
]

PRESETS: dict[str, tuple[str, str, dict]] = {
    "1": (
        "Обычный",
        "проверка раз в 60 сек · выгрузка в 0 МБ",
        {
            "check_interval": 60,
            "motion_sample_seconds": 3,
            "recheck_false_interval": 900,
            "max_click_attempts": 2,
            "auto_unload": True,
        },
    ),
    "2": (
        "Ночной / кино",
        "проверка раз в 5 мин (300 сек) · выгрузка в 0 МБ",
        {
            "check_interval": 300,
            "motion_sample_seconds": 4,
            "recheck_false_interval": 1200,
            "max_click_attempts": 2,
            "auto_unload": True,
        },
    ),
    "3": (
        "Быстрый отклик",
        "проверка раз в 30 сек · модель остаётся в памяти",
        {
            "check_interval": 30,
            "motion_sample_seconds": 2,
            "recheck_false_interval": 300,
            "max_click_attempts": 2,
            "auto_unload": False,
        },
    ),
}

PROMPT_CHECK = """Посмотри на скриншот экрана.
Есть ли на экране всплывающее окно проверки вроде "Вы ещё смотрите?" (с выбором числа ИЛИ просто с кнопкой продолжения)?

1) Окно "Вы ещё смотрите?" С ВЫБОРОМ ЧИСЛА (type: "check"):
   Всплывающее модальное окно ПОВЕРХ видео с явным текстом задания ("Вы ещё смотрите?" / "Нажмите на число ...").
   ВАЖНО: ряд номеров серий под плеером (187, 188, 189...) — это НЕ проверка, его НИКОГДА не считай окном "check".
   На цифрах могут быть мелкие визуальные помехи и штрихи — игнорируй их.
   - Прочитай целевое число из задания ("Нажмите на число ...") — запиши в "answer".
   - Прочитай слева направо ВСЕ 4 кнопки с вариантами ответа в ряду (НЕ верхнее число-подсказку и НЕ "Хватит на сегодня") — запиши в "options".
   - КООРДИНАТЫ ВЫБИРАЕТ ПРОГРАММА, не ты. Верни bbox_2d ВСЕГО РЯДА ИЗ ЧЕТЫРЁХ КНОПОК:
     левая граница — внешний левый край 1-й кнопки, правая — внешний правый край 4-й,
     верх и низ охватывают все 4 кнопки. НЕ возвращай рамку одной кнопки или части ряда.
     Если не уверен в положении ряда — верни {"found": false}.
   {"found": true, "type": "check", "answer": "<число>", "options": ["<в1>", "<в2>", "<в3>", "<в4>"], "bbox_2d": [x1, y1, x2, y2]}

2) Окно "Вы ещё смотрите?" БЕЗ ЧИСЕЛ — с кнопкой продолжения (type: "continue"):
   Всплывающее окно с вопросом "Вы ещё смотрите?" / "Поставили на паузу..." и кнопкой вроде "Продолжить просмотр", "Продолжить", "Да, смотрю", "Смотреть дальше".
   - Выбери ТОЛЬКО кнопку продолжения (НИКОГДА не нажимай "Хватит на сегодня", "Нет" или крестик закрытия):
   {"found": true, "type": "continue", "answer": "Продолжить просмотр", "bbox_2d": [x1, y1, x2, y2]}

Если ТАКОГО ОКНА НЕТ, верни строго:
{"found": false}

Координаты bbox_2d строго в шкале от 0 до 1000. Не пиши ничего, кроме валидного JSON."""

PROMPT_FULL = """Посмотри на скриншот экрана. Определи состояние видеоплеера:

1) Проверка "Вы ещё смотрите?" С ВЫБОРОМ ЧИСЛА (type: "check"):
   Всплывающее модальное окно ПОВЕРХ видео с явным текстом задания ("Вы ещё смотрите?" / "Нажмите на число ...") и рядом кнопок.
   ВАЖНО: ряд номеров серий под плеером (187, 188, 189...) — это НЕ проверка, его НИКОГДА не считай окном "check".
   На цифрах могут быть мелкие визуальные помехи — игнорируй их.
   - Прочитай целевое число из задания ("Нажмите на число ...") в "answer".
   - Перечисли слева направо все 4 кнопки с вариантами ответа в "options" (НЕ верхнее число-подсказку и НЕ "Хватит на сегодня").
   - КООРДИНАТЫ ВЫБИРАЕТ ПРОГРАММА, не ты. Верни bbox_2d ВСЕГО РЯДА ИЗ ЧЕТЫРЁХ КНОПОК:
     левая граница — внешний левый край 1-й кнопки, правая — внешний правый край 4-й,
     верх и низ охватывают все 4 кнопки. НЕ возвращай рамку одной кнопки или части ряда.
     Если не уверен в положении ряда — верни {"found": false}.
   {"found": true, "type": "check", "answer": "<число>", "options": ["<в1>", "<в2>", "<в3>", "<в4>"], "bbox_2d": [x1, y1, x2, y2]}

2) Проверка "Вы ещё смотрите?" БЕЗ ЧИСЕЛ — с кнопкой продолжения (type: "continue"):
   Всплывающее окно с вопросом "Вы ещё смотрите?" / "Поставили на паузу...", где вместо чисел есть кнопка продолжения ("Продолжить просмотр", "Продолжить", "Да, смотрю", "Смотреть дальше") и кнопка отказа ("Хватит на сегодня", "Нет").
   - Выбери ТОЛЬКО кнопку продолжения и верни bbox_2d ТОЛЬКО этой кнопки (НИКОГДА не нажимай "Хватит на сегодня" или отказ):
   {"found": true, "type": "continue", "answer": "Продолжить просмотр", "bbox_2d": [x1, y1, x2, y2]}

3) Ошибка или сбой видеоплеера (type: "player_error"):
   Чёрный или тёмный экран плеера с сообщением об ошибке воспроизведения/соединения и ВИДИМОЙ кнопкой действия.
   Твоя задача — проанализировать кнопки и выбрать ту, которая вернёт воспроизведение серии:
   - Сначала приоритет у кнопок восстановления: "Переподключиться", "Повторить", "Попробовать снова", "Обновить", "Перезагрузить", "Продолжить" или кнопка Play.
   - Если таких кнопок нет — выбери "Выйти из полноэкранного режима" или другую кнопку, которая разблокирует плеер.
   - НЕ нажимай "Хватит на сегодня", "Назад" и системный крестик закрытия вкладки/окна браузера.
   - Перечисли видимые кнопки ошибки в "options", выбранную кнопку в "answer" и верни bbox_2d ТОЛЬКО этой кнопки:
   {"found": true, "type": "player_error", "answer": "Повторить", "options": ["Повторить"], "bbox_2d": [x1, y1, x2, y2]}

4) Идёт загрузка / буферизация (loading: true):
   Кнопок ошибки и окна проверки НЕТ, но внутри видеоплеера виден индикатор загрузки (круглое кольцо/колёсико, спиннер любого цвета — фиолетовый, белый и т.д., полоса буферизации или надпись "Загрузка...").
   Важно: фон видео при этом может быть ЛЮБЫМ — как чёрным/тёмным, так и обычным ярким замершим кадром серии (даже если плеер не на весь экран).
   Плеер сам пытается запустить серию — вмешиваться НЕ нужно. Верни строго:
   {"found": false, "loading": true}

5) Ошибка сети / страница браузера без интернета (offline: true):
   Системная заглушка браузера вроде "Нет подключения к интернету", "Не удаётся получить доступ к сайту", "ERR_INTERNET_DISCONNECTED", "ERR_NAME_NOT_RESOLVED", "502 Bad Gateway", "504 Gateway Timeout".
   Верни строго:
   {"found": false, "offline": true}

6) Во всех остальных случаях (просто тёмный кадр, титры, обычный сайт, рабочий стол или обычная пауза без всплывающего окна, ошибки и загрузки) верни строго:
{"found": false}

Координаты bbox_2d строго в шкале от 0 до 1000. Не пиши ничего, кроме валидного JSON."""

PROMPT = PROMPT_FULL


PROMPT_POST_RELOAD = """Страницу с видеоплеером только что обновили по F5. Посмотри на скриншот и найди основной видеоплеер на странице.

Отличительные черты остановленного плеера:
- Крупная область видеоплеера с большой круглой кнопкой Play (часто фиолетовой с белым треугольником ▶) по центру.
- Ниже названия серии/кнопки Play может быть кнопка продолжения с последней минуты вроде "Продолжить с 44:31 · 1 эп." (появляется при хорошем интернете).

Выбери СТРОГО ОДНО действие:

1) Если плеер виден И на нём есть кнопка продолжения с сохранённого времени ("Продолжить с ..." / "Продолжить просмотр"):
   ПРИОРИТЕТ №1 — нажми именно её, чтобы не потерять минуту просмотра. Верни:
   {"action": "click_resume", "answer": "Продолжить с ...", "bbox_2d": [x1, y1, x2, y2]}

2) Если плеер виден, кнопки "Продолжить с ..." НЕТ, но есть центральная кнопка Play (большой кружок с ▶) или кнопка "Повторить" / "Переподключиться":
   Выбери кнопку Play (или "Повторить"). Верни:
   {"action": "click_play", "answer": "Play", "bbox_2d": [x1, y1, x2, y2]}

3) Если видеоплеер виден И видео уже воспроизводится (идёт кадр серии, НЕТ центральной кнопки Play, НЕТ кнопки "Продолжить с ...", НЕТ ошибки и НЕТ спиннера загрузки):
   {"action": "playing"}

4) Если страница или сам плеер ещё прогружаются (виден спиннер/колёсико загрузки внутри плеера, но кнопок Play / "Продолжить с ..." ещё нет):
   {"action": "loading"}

5) Если на экране системная ошибка браузера ("Нет подключения к интернету", ERR_...), проверка Cloudflare/капча входа или совсем посторонняя страница без сайта с видео:
   {"action": "abort"}

6) Если основного видеоплеера на видимой части страницы сейчас НЕТ (он уехал выше или ниже при прокрутке):
   {"action": "not_found"}

Координаты bbox_2d строго в шкале от 0 до 1000. Не пиши ничего, кроме валидного JSON."""


PROMPT_FULLSCREEN = """Видеоплеер только что запустил воспроизведение после обновления страницы.
Посмотри на скриншот и определи, можно ли развернуть плеер на весь экран:

1) Если плеер УЖЕ развёрнут на весь экран (не видно вкладок, адресной строки браузера и элементов сайта вокруг видео):
   {"action": "already_fullscreen"}

2) Если плеер находится внутри страницы И прямо НА ВИДЕО видна нижняя панель управления плеера (кнопка паузы, таймлайн, шестерёнка ⚙) с кнопкой полноэкранного режима:
   - Это САМАЯ ПРАВАЯ иконка на нижней панели плеера — 4 открытых уголка ⛶ с пустым центром (правее шестерёнки ⚙ и правее «Картинка в картинке»).
   - НИКОГДА не нажимай на «Картинка в картинке» (ни на панели плеера, ни на плавающей кнопке Firefox) и НИКОГДА не нажимай на виджет чата или любые кнопки сайта в углу страницы за пределами видеоплеера.
   - Верни bbox_2d ТОЛЬКО самой правой иконки из 4 уголков ⛶:
   {"action": "click_fullscreen", "bbox_2d": [x1, y1, x2, y2]}

3) Если нижняя панель управления плеера скрыта или иконка ⛶ не видна:
   {"action": "not_found"}

Координаты bbox_2d строго в шкале от 0 до 1000. Не пиши ничего, кроме валидного JSON."""


def build_prompt(
    recover_player_errors: bool = True,
    failed_button: str | None = None,
    failed_buttons: list[str] | tuple[str, ...] | None = None,
) -> str:
    """Формирует промпт с учётом режима восстановления плеера и уже не сработавших кнопок."""
    if not recover_player_errors:
        return PROMPT_CHECK

    tried: list[str] = []
    if failed_buttons:
        for b in failed_buttons:
            name = str(b).strip()
            if name and name not in tried:
                tried.append(name)
    if failed_button:
        name = str(failed_button).strip()
        if name and name not in tried:
            tried.append(name)

    if tried:
        joined = ", ".join(f'"{b}"' for b in tried)
        return (
            PROMPT_FULL
            + f"\n\nВажно: предыдущие клики по кнопкам ({joined}) не запустили видео. "
            "Если кнопка пропала и сейчас идёт загрузка (в плеере крутится колёсико/спиннер поверх чёрного экрана или замершего кадра видео без кнопок ошибки), "
            'НЕ вмешивайся и верни {"found": false, "loading": true}. '
            "Если ошибка с кнопками осталась: НЕ нажимай повторно уже не сработавшую кнопку, если есть другой вариант; "
            "если кнопка одна — нажми её повторно."
        )
    return PROMPT_FULL


# ════════════════════════════════════════════════════════════════
#  КОНСОЛЬНЫЙ ИНТЕРФЕЙС · пастель Catppuccin, без новых зависимостей
# ════════════════════════════════════════════════════════════════
class C:
    """Палитра (truecolor ANSI)."""
    PINK = "245;194;231"; MAUVE = "203;166;247"; GREEN = "166;227;161"
    YELLOW = "249;226;175"; RED = "243;139;168"; BLUE = "137;180;250"
    TEAL = "148;226;213"; TEXT = "205;214;244"; SUB = "166;173;200"; DIM = "108;112;134"


def _disable_quick_edit() -> None:
    """Отключает QuickEdit Mode в консоли Windows, чтобы случайный клик по окну
    не замораживал вывод скрипта до нажатия Enter."""
    if os.name != "nt":
        return
    try:
        k = ctypes.windll.kernel32
        h_in = k.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h_in, ctypes.byref(mode)):
            # Снимаем ENABLE_QUICK_EDIT_MODE (0x0040) и включаем ENABLE_EXTENDED_FLAGS (0x0080)
            new_mode = (mode.value & ~0x0040) | 0x0080
            k.SetConsoleMode(h_in, new_mode)
    except Exception:
        pass


def _flush_console_input() -> None:
    """Очищает буфер ввода Windows после Ctrl+C, чтобы input() не проскакивал."""
    if os.name != "nt":
        return
    try:
        k = ctypes.windll.kernel32
        h_in = k.GetStdHandle(-10)
        k.FlushConsoleInputBuffer(h_in)
    except Exception:
        pass


def _enable_ansi() -> bool:
    """Включает ANSI-цвета в консоли Windows, отключает QuickEdit и проверяет TTY."""
    if os.name == "nt":
        try:
            k = ctypes.windll.kernel32
            h = k.GetStdHandle(-11)
            mode = ctypes.c_uint32()
            if k.GetConsoleMode(h, ctypes.byref(mode)):
                k.SetConsoleMode(h, mode.value | 0x0004)
        except Exception:
            pass
        _disable_quick_edit()
    isatty = getattr(sys.stdout, "isatty", None)
    return bool(isatty and isatty()) and os.environ.get("NO_COLOR") is None


USE_COLOR = _enable_ansi()


def _c(rgb: str, s: str, bold: bool = False) -> str:
    if not USE_COLOR:
        return s
    return f"\x1b[{'1;' if bold else ''}38;2;{rgb}m{s}\x1b[0m"


def clear_screen() -> None:
    """Полностью очищает окно терминала при переходе между экранами."""
    isatty = getattr(sys.stdout, "isatty", None)
    if not (isatty and isatty()):
        return
    if USE_COLOR:
        # Очищаем без запуска дочернего cmd.exe, чтобы не сбрасывать режим консоли
        sys.stdout.write("\x1b[2J\x1b[3J\x1b[H")
        sys.stdout.flush()
    else:
        os.system("cls" if os.name == "nt" else "clear")
        _disable_quick_edit()


_ICON = {"info": "·", "ok": "✓", "warn": "!", "err": "✗",
         "ai": "◆", "click": "➤", "sleep": "z", "lm": "▣"}
_TONE = {"info": C.SUB, "ok": C.GREEN, "warn": C.YELLOW, "err": C.RED,
         "ai": C.MAUVE, "click": C.PINK, "sleep": C.BLUE, "lm": C.TEAL}


_FILE_LOGGER: logging.Logger | None = None


def setup_file_logger(enabled: bool, log_path: str = LOG_PATH) -> None:
    """Настраивает или отключает запись чистого (без ANSI) лога в файл с ротацией."""
    global _FILE_LOGGER
    logger = logging.getLogger("nezuko.file")
    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass
    _FILE_LOGGER = None
    if not enabled:
        return
    try:
        handler = RotatingFileHandler(
            log_path,
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.setLevel(logging.INFO)
        logger.propagate = False
        logger.addHandler(handler)
        _FILE_LOGGER = logger
    except OSError:
        _FILE_LOGGER = None


def log(msg: str, kind: str = "info", monitor: int | None = None) -> None:
    """Единая строка лога: [время] [M<n>] иконка сообщение (в консоль и в nezuko.log)."""
    now_str = f"{datetime.now():%H:%M:%S}"
    icon = _ICON.get(kind, "·")
    ts = _c(C.DIM, f"[{now_str}]")
    tag = f" {_c(C.BLUE, f'[M{monitor}]')}" if monitor is not None else ""
    body = _c(_TONE.get(kind, C.TEXT), f"{icon} {msg}",
              bold=kind in ("click", "err"))
    print(f"{ts}{tag} {body}", flush=True)

    if _FILE_LOGGER is not None:
        date_str = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
        plain_tag = f" [M{monitor}]" if monitor is not None else ""
        try:
            _FILE_LOGGER.info(f"[{date_str}]{plain_tag} {icon} {msg}")
        except Exception:
            pass


def banner() -> None:
    """Стартовая заставка: коробка со спящей Незуко."""
    print()
    print("   " + _c(C.DIM, "┌─────────────┐"))
    print("   " + _c(C.DIM, "│   z  Z  z   │") + "   " + _c(C.PINK, "N E Z U K O", bold=True) + _c(C.DIM, f"  ·  v{__version__}"))
    print("   " + _c(C.DIM, "│   ( -.- )   │") + "   " + _c(C.SUB, "спит в коробке · просыпается, когда нужна"))
    print("   " + _c(C.DIM, "│    /|\\      │") + "   " + _c(C.DIM, "локальный страж проверки «Вы ещё смотрите?»"))
    print("   " + _c(C.DIM, "└─────────────┘"))
    print()


def _sleep_interruptible(seconds: float) -> None:
    """Спит короткими шагами, чтобы Ctrl+C срабатывал мгновенно на Windows."""
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.25, remaining))


# ════════════════════════════════════════════════════════════════
#  WINDOWS · DPI-awareness для корректных координат на любом числе
#  мониторов и при масштабировании экрана
# ════════════════════════════════════════════════════════════════
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_ES_DISPLAY_REQUIRED = 0x00000002


def set_keep_awake(enabled: bool) -> None:
    """Не даёт Windows гасить дисплей во время активного наблюдения (безопасный no-op вне Windows)."""
    if os.name != "nt":
        return
    try:
        flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED | _ES_DISPLAY_REQUIRED if enabled else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


def get_foreground_window() -> int | None:
    """Возвращает дескриптор активного окна Windows (безопасный no-op вне Windows)."""
    if os.name != "nt":
        return None
    try:
        hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        return hwnd if hwnd else None
    except Exception:
        return None


def restore_foreground_window(hwnd: int | None) -> None:
    """Возвращает фокус в ранее активное окно Windows после фонового клика на другом мониторе."""
    if os.name != "nt" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        current = int(user32.GetForegroundWindow())
        if current != hwnd and user32.IsWindow(hwnd):
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


# ════════════════════════════════════════════════════════════════
#  НАСТРОЙКИ И ПРЕСЕТЫ · загрузка, сохранение, валидация, экраны
# ════════════════════════════════════════════════════════════════

def _coerce_config_value(key: str, val: object, default: object) -> object:
    if isinstance(default, bool):
        return val if isinstance(val, bool) else default
    if isinstance(default, int):
        if isinstance(val, bool):
            return default
        try:
            num = int(val)
        except (TypeError, ValueError):
            return default
        if key in ("max_debug_files", "stuck_reload_cycles"):
            min_val = 0
        elif key == "fast_recheck_seconds":
            min_val = 5
        else:
            min_val = 1
        return max(min_val, num)
    if isinstance(default, str):
        if not isinstance(val, str) or not val.strip():
            return default
        text = val.strip()
        return text.rstrip("/") if key == "base_host" else text
    return default


def save_config(cfg: dict, config_path: str = CONFIG_PATH) -> bool:
    """Сохраняет словарь настроек в config.json."""
    ordered = {k: cfg.get(k, v) for k, v in DEFAULT_CONFIG.items()}
    try:
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(ordered, f, indent=2, ensure_ascii=False)
            f.write("\n")
        return True
    except OSError as e:
        log(f"Не удалось сохранить config.json ({e}).", kind="warn")
        return False


def load_config(config_path: str = CONFIG_PATH, silent: bool = False) -> dict:
    """Загружает config.json; при первом запуске создаёт файл с настройками по умолчанию."""
    cfg = DEFAULT_CONFIG.copy()

    if not os.path.exists(config_path):
        if save_config(DEFAULT_CONFIG, config_path) and not silent:
            log(f"Создан файл настроек: {config_path}", kind="info")
        return cfg

    try:
        with open(config_path, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        if not silent:
            log(f"Ошибка чтения config.json ({e}) — использую настройки по умолчанию.", kind="warn")
        return cfg

    if not isinstance(raw, dict):
        if not silent:
            log("config.json должен содержать JSON-объект — использую настройки по умолчанию.", kind="warn")
        return cfg

    for key, default in DEFAULT_CONFIG.items():
        if key in raw:
            cfg[key] = _coerce_config_value(key, raw[key], default)

    return cfg


def parse_setting_input(key: str, raw: str) -> tuple[bool, object]:
    """Валидирует ввод пользователя для указанного параметра конфига."""
    default = DEFAULT_CONFIG[key]
    text = raw.strip()

    if isinstance(default, bool):
        low = text.lower()
        if low in ("1", "y", "yes", "true", "on", "да", "д", "вкл"):
            return True, True
        if low in ("0", "n", "no", "false", "off", "нет", "н", "выкл"):
            return True, False
        return False, "Введите «да» или «нет»."

    if isinstance(default, int):
        try:
            num = int(text)
        except ValueError:
            return False, "Нужно ввести целое число."
        if key in ("max_debug_files", "stuck_reload_cycles"):
            min_val = 0
        elif key == "fast_recheck_seconds":
            min_val = 5
        else:
            min_val = 1
        if num < min_val:
            return False, f"Значение должно быть не меньше {min_val}."
        return True, num

    if not text:
        return False, "Значение не может быть пустым."
    if key == "base_host":
        text = text.rstrip("/")
        if not text.startswith(("http://", "https://")):
            return False, "Адрес должен начинаться с http:// или https://"
    return True, text


def apply_preset(cfg: dict, preset_key: str) -> tuple[dict, str | None]:
    """Применяет выбранный пресет и возвращает (новый конфиг, имя пресета)."""
    preset = PRESETS.get(preset_key.strip())
    if preset is None:
        return cfg, None
    name, _, overrides = preset
    updated = cfg.copy()
    updated.update(overrides)
    return updated, name


def detect_preset_name(cfg: dict) -> str:
    """Определяет, совпадают ли текущие настройки с одним из готовых пресетов."""
    for _, (name, _, overrides) in PRESETS.items():
        if all(cfg.get(k) == v for k, v in overrides.items()):
            return name
    return "Свой"


def format_monitors_summary(physical: list[dict]) -> str:
    """Короткая строка о подключённых дисплеях для приветственного экрана."""
    if not physical:
        return "не определены"
    sizes = ", ".join(f"{m['width']}×{m['height']}" for m in physical)
    if len(physical) == 1:
        return f"1 шт. ({sizes})"
    return f"{len(physical)} шт. ({sizes}) · выбор после Enter"


def _format_setting_value(value: object, unit: str) -> str:
    if isinstance(value, bool):
        return _c(C.GREEN, "вкл", bold=True) if value else _c(C.DIM, "выкл")
    text = f"{value} {unit}".strip()
    return _c(C.TEXT, text)


def _render_settings_screen(cfg: dict, notice: tuple[str, str] | None = None) -> None:
    clear_screen()
    preset_name = detect_preset_name(cfg)
    print()
    print(
        "   "
        + _c(C.PINK, "N E Z U K O", bold=True)
        + _c(C.DIM, f"  ·  НАСТРОЙКИ  ·  пресет: {preset_name}")
    )
    print("   " + _c(C.DIM, "─" * 62))
    print(_c(C.DIM, f"   {'№':<4}{'Параметр':<28}Текущее значение"))
    print("   " + _c(C.DIM, "─" * 62))

    for idx, (key, label, unit, _) in enumerate(SETTINGS_SPEC, start=1):
        num = _c(C.PINK, f"{idx:<4}", bold=True)
        val_str = _format_setting_value(cfg[key], unit)
        print(f"   {num}{label:<28}{val_str}")

    print("   " + _c(C.DIM, "─" * 62))
    print(
        "   "
        + _c(C.MAUVE, f"[1-{len(SETTINGS_SPEC)}]", bold=True) + _c(C.SUB, " Изменить  ·  ")
        + _c(C.TEAL, "[P]", bold=True) + _c(C.SUB, " Пресеты  ·  ")
        + _c(C.YELLOW, "[D]", bold=True) + _c(C.SUB, " Сброс")
    )
    print(
        "   "
        + _c(C.GREEN, "[Enter]", bold=True) + _c(C.SUB, " Запустить бота  ·  ")
        + _c(C.BLUE, "[B]", bold=True) + _c(C.SUB, " Главный экран  ·  ")
        + _c(C.DIM, "[Q] Выход")
    )
    if notice is not None:
        msg, kind = notice
        print()
        print("   " + _c(_TONE.get(kind, C.SUB), f"{_ICON.get(kind, '·')} {msg}"))
    print()


def _presets_screen(cfg: dict, config_path: str) -> tuple[dict, tuple[str, str] | None]:
    clear_screen()
    current_name = detect_preset_name(cfg)
    print()
    print("   " + _c(C.TEAL, "ПРЕСЕТЫ ПРОВЕРКИ", bold=True) + _c(C.DIM, f"  ·  сейчас: {current_name}"))
    print("   " + _c(C.DIM, "─" * 62))
    for num, (name, desc, _) in PRESETS.items():
        mark = _c(C.GREEN, " ← активен") if name == current_name else ""
        print(
            f"   {_c(C.PINK, f'[{num}]', bold=True)} "
            f"{_c(C.TEXT, name, bold=True)} — {_c(C.SUB, desc)}{mark}"
        )
    print("   " + _c(C.DIM, "─" * 62))
    print()
    try:
        raw = input(_c(C.SUB, "   Выбери пресет [1-3] или Enter для возврата: ")).strip()
    except (KeyboardInterrupt, EOFError):
        return cfg, None
    if not raw:
        return cfg, None
    updated, preset_name = apply_preset(cfg, raw)
    if preset_name is None:
        return cfg, ("Неверный номер пресета.", "warn")
    save_config(updated, config_path)
    return updated, (f"Применён пресет «{preset_name}» и сохранён в config.json.", "ok")


def settings_menu(config_path: str = CONFIG_PATH) -> str:
    """Интерактивный экран настроек. Возвращает 'start', 'welcome' или 'exit'."""
    cfg = load_config(config_path, silent=True)
    notice: tuple[str, str] | None = None

    while True:
        _render_settings_screen(cfg, notice)
        notice = None

        try:
            choice = input(_c(C.SUB, "   Выбор: ")).strip().lower()
        except (KeyboardInterrupt, EOFError):
            return "exit"

        if choice in ("", "r", "к"):
            return "start"

        if choice in ("b", "и", "0"):
            return "welcome"

        if choice in ("q", "й"):
            return "exit"

        if choice in ("p", "з"):
            cfg, notice = _presets_screen(cfg, config_path)
            continue

        if choice in ("d", "в"):
            cfg = DEFAULT_CONFIG.copy()
            save_config(cfg, config_path)
            notice = ("Настройки сброшены по умолчанию и сохранены.", "ok")
            continue

        if choice.isdigit() and 1 <= int(choice) <= len(SETTINGS_SPEC):
            key, label, unit, hint = SETTINGS_SPEC[int(choice) - 1]

            # Булевы настройки переключаются мгновенно в один клик
            if isinstance(DEFAULT_CONFIG[key], bool):
                cfg[key] = not cfg[key]
                save_config(cfg, config_path)
                state = "вкл" if cfg[key] else "выкл"
                notice = (f"{label}: {state} (сохранено).", "ok")
                continue

            print()
            print("   " + _c(C.TEXT, label, bold=True) + _c(C.DIM, f" · {hint}"))
            cur = f"{cfg[key]} {unit}".strip()
            print("   " + _c(C.SUB, f"Сейчас: {cur}"))
            try:
                raw_val = input(_c(C.SUB, "   Новое значение (Enter — оставить без изменений): "))
            except (KeyboardInterrupt, EOFError):
                continue

            if not raw_val.strip():
                notice = ("Изменение отменено.", "info")
                continue

            ok, result = parse_setting_input(key, raw_val)
            if not ok:
                notice = (str(result), "warn")
                continue

            cfg[key] = result
            save_config(cfg, config_path)
            new_disp = f"{result} {unit}".strip()
            notice = (f"{label}: {new_disp} (сохранено).", "ok")
            continue

        notice = (f"Неизвестная команда. Выбери 1-{len(SETTINGS_SPEC)}, P, D, B, Enter или Q.", "warn")


# ════════════════════════════════════════════════════════════════
#  LM STUDIO · подключение, быстрая проверка, поиск модели, выгрузка
# ════════════════════════════════════════════════════════════════

# Отдельный opener без системных прокси, чтобы VPN не ломал локальные запросы
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def probe_server(base_host: str, target_model_id: str, timeout: float = 2.0) -> tuple[str, str | None]:
    """Быстрая проверка доступности LM Studio для приветственного экрана."""
    try:
        with _NO_PROXY_OPENER.open(f"{base_host}/v1/models", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return "offline", None

    models = [m.get("id", "") for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
    target = target_model_id.lower()
    for mid in models:
        low = mid.lower()
        if low == target or low.endswith(f"/{target}"):
            return "ready", mid
    for mid in models:
        low = mid.lower()
        if low.startswith(target) or f"/{target}" in low:
            return "ready", mid
    return "no_model", None


def probe_monitors() -> list[dict]:
    """Возвращает список физических дисплеев для карточки на приветственном экране."""
    try:
        with mss.MSS() as sct:
            return [dict(m) for m in sct.monitors[1:]]
    except Exception:
        return []


def make_client(base_host: str) -> OpenAI:
    http_client = httpx.Client(trust_env=False, timeout=120)
    return OpenAI(
        base_url=f"{base_host}/v1",
        api_key="lm-studio",
        timeout=120,
        max_retries=1,
        http_client=http_client,
    )


def get_model_id(client: OpenAI, target_model_id: str) -> str:
    models = client.models.list().data
    target = target_model_id.lower()

    for m in models:
        low = m.id.lower()
        if low == target or low.endswith(f"/{target}"):
            return m.id
    for m in models:
        low = m.id.lower()
        if low.startswith(target) or f"/{target}" in low:
            return m.id

    all_ids = [m.id for m in models]
    raise RuntimeError(f"Модель '{target_model_id}' не найдена. Сервер видит только: {all_ids}")


def unload_model(base_host: str, model_id: str) -> None:
    """Выгружает из памяти LM Studio только инстансы указанной модели."""
    target = model_id.lower()
    instance_ids = []
    try:
        with _NO_PROXY_OPENER.open(f"{base_host}/api/v1/models", timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for m in data.get("models", []):
            for inst in m.get("loaded_instances", []):
                inst_id = inst.get("id", "")
                low = inst_id.lower()
                if inst_id and (
                    low == target
                    or low.startswith(f"{target}:")
                    or low.endswith(f"/{target}")
                    or f"/{target}:" in low
                ):
                    instance_ids.append(inst_id)
    except Exception:
        pass

    if not instance_ids:
        instance_ids = [model_id]

    for inst_id in instance_ids:
        try:
            payload = json.dumps({"instance_id": inst_id}).encode("utf-8")
            req = urllib.request.Request(
                f"{base_host}/api/v1/models/unload",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with _NO_PROXY_OPENER.open(req, timeout=10):
                pass
            log(f"Модель '{inst_id}' выгружена из памяти.", kind="lm")
        except Exception as e:
            log(f"Не удалось выгрузить '{inst_id}': {e}", kind="warn")


# ════════════════════════════════════════════════════════════════
#  ПРИВЕТСТВЕННЫЙ ЭКРАН · плавная точка входа для 1 и 2+ мониторов
# ════════════════════════════════════════════════════════════════
def parse_welcome_action(raw: str) -> str:
    """Разбирает выбор на приветственном экране: start / settings / presets / refresh / exit."""
    choice = raw.strip().lower()
    if choice == "":
        return "start"
    if choice in ("s", "ы", "н"):
        return "settings"
    if choice in ("p", "з"):
        return "presets"
    if choice in ("r", "к"):
        return "refresh"
    if choice in ("q", "й"):
        return "exit"
    return "invalid"


def _render_welcome_screen(
    cfg: dict,
    server_state: tuple[str, str | None],
    monitors: list[dict],
    notice: tuple[str, str] | None = None,
) -> None:
    clear_screen()
    banner()

    status, resolved_model = server_state
    if status == "ready":
        srv_badge = _c(C.GREEN, "● LM Studio готов", bold=True)
    elif status == "no_model":
        srv_badge = _c(C.YELLOW, "▲ модель не найдена", bold=True)
    else:
        srv_badge = _c(C.RED, "○ не отвечает")

    preset_name = detect_preset_name(cfg)
    unload_str = "вкл" if cfg["auto_unload"] else "выкл"
    preset_info = f"{preset_name} (раз в {cfg['check_interval']} сек · выгрузка в 0 МБ: {unload_str})"
    mon_info = format_monitors_summary(monitors)
    model_disp = resolved_model or cfg["model_id"]

    print("   " + _c(C.DIM, "─" * 62))
    print(f"   {_c(C.DIM, 'Сервер'.ljust(12))}{_c(C.TEXT, cfg['base_host'])}  {_c(C.DIM, '·')}  {srv_badge}")
    print(f"   {_c(C.DIM, 'Модель'.ljust(12))}{_c(C.TEXT, model_disp)}")
    print(f"   {_c(C.DIM, 'Пресет'.ljust(12))}{_c(C.TEXT, preset_info)}")
    print(f"   {_c(C.DIM, 'Дисплеи'.ljust(12))}{_c(C.TEXT, mon_info)}")
    print("   " + _c(C.DIM, "─" * 62))
    print(
        "   "
        + _c(C.GREEN, "[Enter]", bold=True) + _c(C.SUB, " Запустить  ·  ")
        + _c(C.MAUVE, "[S]", bold=True) + _c(C.SUB, " Настройки  ·  ")
        + _c(C.TEAL, "[P]", bold=True) + _c(C.SUB, " Пресеты  ·  ")
        + _c(C.DIM, "[Q] Выход")
    )

    if status == "offline" and notice is None:
        notice = ("LM Studio не отвечает — включи сервер (Developer → Running) или проверь порт в [S].", "warn")
    elif status == "no_model" and notice is None:
        notice = (f"Модель «{cfg['model_id']}» не найдена на сервере — проверь имя в [S].", "warn")

    if notice is not None:
        msg, kind = notice
        print()
        print("   " + _c(_TONE.get(kind, C.SUB), f"{_ICON.get(kind, '·')} {msg}"))
    print()


def welcome_screen(
    config_path: str = CONFIG_PATH,
    notice: tuple[str, str] | None = None,
) -> tuple[str, tuple[str, str] | None]:
    """Показывает приветственный экран и возвращает (действие, уведомление)."""
    _disable_quick_edit()
    was_missing = not os.path.exists(config_path)
    cfg = load_config(config_path, silent=True)
    if was_missing and notice is None:
        notice = (f"Создан файл настроек: {os.path.basename(config_path)}", "info")

    while True:
        server_state = probe_server(cfg["base_host"], cfg["model_id"])
        monitors = probe_monitors()
        _render_welcome_screen(cfg, server_state, monitors, notice)
        notice = None

        try:
            raw = input(_c(C.SUB, "   Выбор: "))
        except (KeyboardInterrupt, EOFError):
            return "exit", None

        action = parse_welcome_action(raw)
        if action == "refresh":
            cfg = load_config(config_path, silent=True)
            notice = ("Статус обновлён.", "info")
            continue
        if action == "invalid":
            notice = ("Нажми Enter для запуска, S (настройки), P (пресеты), R (обновить) или Q (выход).", "warn")
            continue
        return action, None


# ════════════════════════════════════════════════════════════════
#  ЗАХВАТ ЭКРАНА · кадры, сигнатуры движения, кодирование
# ════════════════════════════════════════════════════════════════

def grab_screen(sct, monitor) -> Image.Image:
    raw = sct.grab(monitor)
    return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")


def screen_signature(img: Image.Image) -> np.ndarray:
    return np.asarray(img.resize((160, 90)).convert("L"), dtype=np.int16)


def screens_similar(
    sig_a: np.ndarray,
    sig_b: np.ndarray,
    global_thresh: float = 1.5,
    block_thresh: float = 4.0,
    min_changed_blocks: int = 2,
) -> bool:
    """Сравнивает два статичных кадра для кэша last_false_sig.
    Использует сетку 8×4: одиночный мигающий блок (напр. часы в углу) игнорируется,
    но тёмное окно проверки на тёмном фоне (4–8 блоков) сразу сбрасывает кэш."""
    diff = np.abs(sig_a - sig_b)
    if float(np.mean(diff)) >= global_thresh:
        return False

    h, w = diff.shape
    if h < 4 or w < 8:
        return True

    changed_blocks = 0
    for row in np.array_split(diff, 4, axis=0):
        for blk in np.array_split(row, 8, axis=1):
            if float(np.mean(blk)) >= block_thresh:
                changed_blocks += 1
                if changed_blocks >= min_changed_blocks:
                    return False
    return True


def spinner_frame_rgb(img: Image.Image) -> np.ndarray:
    """Уменьшает кадр до 480×270 в полном цвете RGB для точной детекции тонкого спиннера."""
    return np.asarray(img.resize((480, 270)), dtype=np.int16)


def detect_spinner_motion(
    sig_before: np.ndarray,
    sig_after: np.ndarray,
    pixel_thresh: int = 12,
    min_pixels: int = 6,
    max_pixels: int = 350,
    max_box_size: int = 28,
) -> bool:
    """Базовый детектор спиннера по двум кадрам (160×90 ч/б или 480×270 RGB)."""
    diff = np.abs(sig_after - sig_before)
    if diff.ndim == 3:
        # Для RGB берём максимум разницы по каналам (фиолетовое кольцо сразу даёт контраст)
        diff_2d = np.max(diff, axis=2)
    else:
        diff_2d = diff

    if float(np.mean(diff_2d)) >= 1.5:
        return False

    h, w = diff_2d.shape
    scale = w / 160.0
    y1, y2 = int(h * 0.15), int(h * 0.82)
    x1, x2 = int(w * 0.10), int(w * 0.78)
    roi = diff_2d[y1:y2, x1:x2]

    ys, xs = np.where(roi >= pixel_thresh)
    count = int(len(ys))
    scaled_min = max(min_pixels, int(min_pixels * scale))
    scaled_max = int(max_pixels * (scale ** 2))
    scaled_box = int(max_box_size * scale)
    if count < scaled_min or count > scaled_max:
        return False

    bw = int(xs.max() - xs.min()) + 1
    bh = int(ys.max() - ys.min()) + 1
    return bw <= scaled_box and bh <= scaled_box


def detect_spinner_in_frames(
    f1: np.ndarray,
    f2: np.ndarray,
    f3: np.ndarray,
    pixel_thresh: int = 14,
) -> bool:
    """Точный RGB-детектор спиннера по 3 быстрым кадрам (шаг 0.35 сек):
    1) На обоих интервалах (1→2 и 2→3) есть компактное пятно анимации в зоне плеера.
    2) Центры этих пятен совпадают (спиннер крутится на одном месте, а не случайное мигание)."""
    if not (detect_spinner_motion(f1, f2, pixel_thresh=pixel_thresh) and detect_spinner_motion(f2, f3, pixel_thresh=pixel_thresh)):
        return False

    def center_of_motion(a: np.ndarray, b: np.ndarray) -> tuple[float, float] | None:
        d = np.abs(b - a)
        d2 = np.max(d, axis=2) if d.ndim == 3 else d
        h, w = d2.shape
        roi = d2[int(h * 0.15):int(h * 0.82), int(w * 0.10):int(w * 0.78)]
        ys, xs = np.where(roi >= pixel_thresh)
        if len(ys) == 0:
            return None
        return float(np.mean(xs)), float(np.mean(ys))

    c1 = center_of_motion(f1, f2)
    c2 = center_of_motion(f2, f3)
    if c1 is None or c2 is None:
        return False

    dist = ((c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2) ** 0.5
    max_shift = 12.0 * (f1.shape[1] / 160.0)
    return dist <= max_shift


def probe_spinner_rgb(sct, monitor: dict, first_img: Image.Image) -> bool:
    """Снимает ещё 2 быстрых кадра с шагом 0.35 сек (в 480×270 RGB) для надёжной детекции спиннера."""
    f1 = spinner_frame_rgb(first_img)
    _sleep_interruptible(0.35)
    f2 = spinner_frame_rgb(grab_screen(sct, monitor))
    _sleep_interruptible(0.35)
    f3 = spinner_frame_rgb(grab_screen(sct, monitor))
    return detect_spinner_in_frames(f1, f2, f3)


def encode_image(img: Image.Image) -> str:
    resized = img.copy()
    resized.thumbnail((1280, 720))
    buf = io.BytesIO()
    resized.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


# ════════════════════════════════════════════════════════════════
#  КООРДИНАТЫ И ОТВЕТ ИИ · чистые функции (покрываются тестами)
# ════════════════════════════════════════════════════════════════

def parse_ai_response(text: str) -> dict:
    """Извлекает JSON из ответа модели, отрезая возможный блок <think>."""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    match = re.search(r"\{.*\}", cleaned, re.S)
    if not match:
        log(f"Ответ модели без JSON: {cleaned}", kind="warn")
        return {"found": False}
    try:
        parsed = json.loads(match.group(0))
        return parsed if isinstance(parsed, dict) else {"found": False}
    except json.JSONDecodeError:
        log(f"Битый JSON: {cleaned}", kind="warn")
        return {"found": False}


def parse_bbox(bbox: object) -> list[float] | None:
    """Валидирует bbox_2d и возвращает [x1, y1, x2, y2] в шкале 0..1000 или None."""
    if not isinstance(bbox, list) or len(bbox) != 4:
        return None
    try:
        coords = [float(v) for v in bbox]
    except (TypeError, ValueError):
        return None
    if not all(0.0 <= v <= 1000.0 for v in coords):
        return None
    return coords


def _digits_only(value: object) -> str:
    return re.sub(r"\D+", "", str(value or ""))


def is_forbidden_answer(answer: object) -> bool:
    """Блокирует случайный клик по кнопкам отказа вроде «Хватит на сегодня»."""
    low = str(answer or "").strip().lower()
    return any(bad in low for bad in ("хватит на сегодня", "не смотрю", "выйти из видео"))


def is_sequential_options(options: object) -> bool:
    """Распознаёт ряд последовательных номеров серий под плеером (187, 188, 189, 190...),
    чтобы модель в оконном режиме никогда не кликнула по панели эпизодов вместо капчи."""
    if not isinstance(options, list) or len(options) < 3:
        return False
    digits = [_digits_only(o) for o in options]
    if not all(digits):
        return False
    try:
        nums = [int(d) for d in digits]
    except ValueError:
        return False
    return all(nums[i + 1] - nums[i] == 1 for i in range(len(nums) - 1))


def should_keep_model_warm(
    stuck_cycles: dict[int, int],
    fast_recheck_left: dict[int, int],
) -> bool:
    """Возвращает True, пока идёт серия сбоев/буферизации или быстрая перепроверка,
    чтобы не выгружать модель в 0 МБ и не грузить её заново каждые 15 секунд."""
    return any(v > 0 for v in stuck_cycles.values()) or any(v > 0 for v in fast_recheck_left.values())


def resolve_button_bbox(
    result: dict,
    coords: list[float],
    screen_aspect: float = 16 / 9,
) -> tuple[list[float] | None, bool]:
    """Безопасная обработка числовой проверки (type='check').

    Контракт: модель ОБЯЗАНА вернуть рамку ВСЕГО ряда из 4 кнопок, а нужную кнопку
    определяет Python по индексу answer в options. Координаты отдельной кнопки
    от модели больше не принимаются.

    Любая сомнительная геометрия -> (None, False): клика не будет.
    Проверки:
      1) options — ровно 4 различные кнопки с числами, не ряд номеров серий;
      2) answer встречается среди options ровно один раз;
      3) рамка по форме похожа на ряд из 4 кнопок (отношение сторон считается
         в ПИКСЕЛЯХ: нормализованные 0..1000 растянуты по осям неодинаково).
    Кнопки 'continue' и 'player_error' не трогаются."""
    if result.get("type", "check") != "check":
        return coords, False

    ans = _digits_only(result.get("answer"))
    if not ans:
        # Текстовая кнопка (напр. модель пометила «Продолжить просмотр» как check) — не режем и не блокируем
        return coords, False

    options = result.get("options")
    if not isinstance(options, list) or len(options) != 4:
        return None, False
    if is_sequential_options(options):
        return None, False

    norm = [_digits_only(o) for o in options]
    if not all(norm) or len(set(norm)) != 4 or norm.count(ans) != 1:
        return None, False

    rx1, rx2 = sorted([coords[0], coords[2]])
    ry1, ry2 = sorted([coords[1], coords[3]])
    width = rx2 - rx1
    height = ry2 - ry1
    if height <= 0 or width <= 0:
        return None, False

    pixel_aspect = (width / height) * screen_aspect
    if not (ROW_MIN_ASPECT <= pixel_aspect <= ROW_MAX_ASPECT):
        return None, False

    idx = norm.index(ans)
    slot = width / 4.0
    return [round(rx1 + idx * slot, 1), ry1, round(rx1 + (idx + 1) * slot, 1), ry2], True


def crop_center_zoom(
    img: Image.Image,
    frac: float = 0.5,
) -> tuple[Image.Image, tuple[float, float, float, float]]:
    """Вырезает центральную область кадра (по умолчанию 50% ширины и высоты) и увеличивает
    её до 1280 px по ширине. Возвращает (изображение, (offset_x, offset_y, frac_w, frac_h))
    для обратного пересчёта координат в систему полного кадра."""
    w, h = img.size
    left = int(w * (1 - frac) / 2)
    top = int(h * (1 - frac) / 2)
    cw = max(1, int(w * frac))
    ch = max(1, int(h * frac))
    crop = img.crop((left, top, left + cw, top + ch))
    crop = crop.resize((1280, max(1, round(1280 * ch / cw))), Image.LANCZOS)
    return crop, (left / w, top / h, cw / w, ch / h)


def remap_bbox_from_crop(bbox: object, box: tuple[float, float, float, float]) -> object:
    """Переводит bbox_2d (0..1000 относительно обрезки) в 0..1000 относительно полного кадра."""
    c = parse_bbox(bbox)
    if c is None:
        return bbox
    ox, oy, fw, fh = box
    return [
        ox * 1000 + c[0] * fw,
        oy * 1000 + c[1] * fh,
        ox * 1000 + c[2] * fw,
        oy * 1000 + c[3] * fh,
    ]


def bbox_to_click(coords: list[float], monitor: dict) -> tuple[int, int]:
    """Переводит нормализованный bbox (0..1000) в абсолютные координаты клика."""
    x1, y1, x2, y2 = coords
    cx = (x1 + x2) / 2.0
    cy = (y1 + y2) / 2.0
    click_x = int(monitor["left"] + (cx / 1000.0) * monitor["width"])
    click_y = int(monitor["top"] + (cy / 1000.0) * monitor["height"])
    return click_x, click_y


# ════════════════════════════════════════════════════════════════
#  DEBUG · скриншоты кликов с рамкой и крестом
# ════════════════════════════════════════════════════════════════

def cleanup_debug_screenshots(
    debug_dir: str = DEBUG_DIR,
    max_files: int = DEFAULT_CONFIG["max_debug_files"],
) -> None:
    if max_files <= 0 or not os.path.isdir(debug_dir):
        return
    files = sorted(
        f for f in os.listdir(debug_dir)
        if f.startswith("click_") and f.endswith(".jpg")
    )
    for old_file in files[:-max_files]:
        try:
            os.remove(os.path.join(debug_dir, old_file))
        except OSError:
            pass


def save_debug_screenshot(
    img: Image.Image,
    bbox: list[float],
    answer,
    max_files: int = DEFAULT_CONFIG["max_debug_files"],
) -> str:
    os.makedirs(DEBUG_DIR, exist_ok=True)
    debug_img = img.copy()
    draw = ImageDraw.Draw(debug_img)

    w, h = debug_img.size
    x1, y1, x2, y2 = bbox

    px1, px2 = sorted([(x1 / 1000.0) * w, (x2 / 1000.0) * w])
    py1, py2 = sorted([(y1 / 1000.0) * h, (y2 / 1000.0) * h])
    cx = (px1 + px2) / 2.0
    cy = (py1 + py2) / 2.0

    draw.rectangle([px1, py1, px2, py2], outline="#00FF66", width=4)

    cross = 22
    draw.line([cx - cross, cy, cx + cross, cy], fill="#FF2222", width=3)
    draw.line([cx, cy - cross, cx, cy + cross], fill="#FF2222", width=3)
    r = 9
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill="#FF2222", outline="#FFFFFF", width=2)

    safe_answer = re.sub(r"[^0-9A-Za-zА-Яа-яЁё_-]", "", str(answer).replace(" ", "_"))[:32] or "unknown"
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    filepath = os.path.join(DEBUG_DIR, f"click_{stamp}_ans-{safe_answer}.jpg")
    debug_img.save(filepath, format="JPEG", quality=90)
    cleanup_debug_screenshots(DEBUG_DIR, max_files=max_files)
    return filepath


# ════════════════════════════════════════════════════════════════
#  AI · запрос к локальной vision-модели
# ════════════════════════════════════════════════════════════════

def _ask_vision(
    client: OpenAI,
    model_id: str,
    img: Image.Image,
    prompt_text: str,
    temperature: float = 0.0,
    auto_unload: bool = True,
) -> dict:
    b64 = encode_image(img)
    kwargs: dict = {
        "model": model_id,
        "temperature": temperature,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt_text},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    },
                ],
            }
        ],
    }
    # Страховочный TTL отправляем только в режиме автовыгрузки;
    # при auto_unload=False модель остаётся в памяти без принудительного сброса.
    if auto_unload:
        kwargs["extra_body"] = {"ttl": 180}

    response = client.chat.completions.create(**kwargs)
    return parse_ai_response(response.choices[0].message.content or "")


def ask_ai(
    client: OpenAI,
    model_id: str,
    img: Image.Image,
    temperature: float = 0.0,
    auto_unload: bool = True,
    recover_player_errors: bool = True,
    failed_button: str | None = None,
    failed_buttons: list[str] | tuple[str, ...] | None = None,
) -> dict:
    prompt_text = build_prompt(
        recover_player_errors=recover_player_errors,
        failed_button=failed_button,
        failed_buttons=failed_buttons,
    )
    return _ask_vision(
        client,
        model_id,
        img,
        prompt_text,
        temperature=temperature,
        auto_unload=auto_unload,
    )


def ask_ai_post_reload(
    client: OpenAI,
    model_id: str,
    img: Image.Image,
    temperature: float = 0.0,
    auto_unload: bool = True,
) -> dict:
    """Специализированный запрос после F5: ищет плеер, кнопку «Продолжить с ...» или Play."""
    return _ask_vision(
        client,
        model_id,
        img,
        PROMPT_POST_RELOAD,
        temperature=temperature,
        auto_unload=auto_unload,
    )


def ask_ai_fullscreen(
    client: OpenAI,
    model_id: str,
    img: Image.Image,
    temperature: float = 0.0,
    auto_unload: bool = True,
) -> dict:
    """Запрос после запуска видео: ищет иконку полноэкранного режима ⛶ на панели плеера."""
    return _ask_vision(
        client,
        model_id,
        img,
        PROMPT_FULLSCREEN,
        temperature=temperature,
        auto_unload=auto_unload,
    )


def _check_video_moving(sct, monitor: dict, settle_wait: float = 2.0) -> tuple[bool, Image.Image, np.ndarray]:
    """Ждёт settle_wait сек, затем сравнивает два кадра через 2 сек и возвращает (движется, кадр, сигнатура)."""
    _sleep_interruptible(settle_wait)
    sig_c1 = screen_signature(grab_screen(sct, monitor))
    _sleep_interruptible(2.0)
    img_c2 = grab_screen(sct, monitor)
    sig_c2 = screen_signature(img_c2)
    moving = float(np.mean(np.abs(sig_c2 - sig_c1))) >= 1.0
    return moving, img_c2, sig_c2


def _scroll_monitor(sct, monitor: dict, clicks: int) -> tuple[Image.Image, bool]:
    """Прокручивает страницу на нужном мониторе и сообщает, сдвинулся ли экран."""
    before_sig = screen_signature(grab_screen(sct, monitor))
    old_x, old_y = pyautogui.position()
    # Ставим курсор в левую-среднюю область (25% ширины), чтобы не скроллить
    # правую боковую панель со списком серий или открытое справа окно консоли
    focus_x = int(monitor["left"] + monitor["width"] * 0.25)
    focus_y = int(monitor["top"] + monitor["height"] * 0.5)
    pyautogui.moveTo(focus_x, focus_y)
    pyautogui.scroll(clicks)
    pyautogui.moveTo(old_x, old_y)
    _sleep_interruptible(1.0)
    after_img = grab_screen(sct, monitor)
    after_sig = screen_signature(after_img)
    changed = float(np.mean(np.abs(after_sig - before_sig))) >= 0.3
    return after_img, changed


def _wait_page_settled(sct, monitor: dict, initial_wait: float = 6.0, extra_checks: int = 2) -> Image.Image:
    """Ждёт завершения отрисовки страницы после F5, чтобы не принимать прогрузку
    элементов сайта или прыжок скролла за автозапуск видео."""
    _sleep_interruptible(initial_wait)
    prev_img = grab_screen(sct, monitor)
    prev_sig = screen_signature(prev_img)
    for _ in range(extra_checks):
        _sleep_interruptible(2.0)
        cur_img = grab_screen(sct, monitor)
        cur_sig = screen_signature(cur_img)
        if float(np.mean(np.abs(cur_sig - prev_sig))) < 1.0:
            return cur_img
        prev_img = cur_img
        prev_sig = cur_sig
    return prev_img


def trigger_page_reload(monitor: dict) -> None:
    """Ставит фокус на окно на нужном мониторе (по безопасному левому краю) и нажимает F5."""
    old_x, old_y = pyautogui.position()
    focus_x = int(monitor["left"] + max(12, monitor["width"] * 0.015))
    focus_y = int(monitor["top"] + monitor["height"] * 0.5)
    pyautogui.click(focus_x, focus_y)
    _sleep_interruptible(0.25)
    pyautogui.press("f5")
    pyautogui.moveTo(old_x, old_y)


def enter_fullscreen(
    sct,
    monitor: dict,
    idx: int,
    client: OpenAI,
    model_id: str,
    auto_unload: bool,
    save_debug: bool,
    max_debug_files: int,
    player_point: tuple[int, int] | None = None,
    allow_hotkey_fallback: bool = True,
) -> bool:
    """Возвращает плеер в полноэкранный режим после запуска видео:
    1) Если плеер гарантированно в фокусе после клика Play/Продолжить (allow_hotkey_fallback=True),
       сразу разворачивает его клавишей F — мгновенно и без риска промахнуться в PiP или чат сайта.
    2) Иначе (автозапуск без клика) проводит курсором по плееру, чтобы проявить панель,
       и ищет иконку ⛶ через Qwen3-VL."""
    if allow_hotkey_fallback:
        pyautogui.press("f")
        log("Развернул плеер в полноэкранный режим клавишей F.", kind="click", monitor=idx)
        _sleep_interruptible(0.6)
        return True

    old_x, old_y = pyautogui.position()
    hover_x, hover_y = (
        player_point
        if player_point is not None
        else (
            int(monitor["left"] + monitor["width"] * 0.4),
            int(monitor["top"] + monitor["height"] * 0.5),
        )
    )
    nudge_x = min(monitor["left"] + monitor["width"] - 5, hover_x + 70)

    try:
        # Проявляем скрытую панель управления плеера заметным движением мыши без клика
        pyautogui.moveTo(hover_x, hover_y)
        _sleep_interruptible(0.15)
        pyautogui.moveTo(nudge_x, hover_y)
        _sleep_interruptible(0.55)
        fs_img = grab_screen(sct, monitor)

        t0 = time.time()
        res = ask_ai_fullscreen(client, model_id, fs_img, temperature=0.0, auto_unload=auto_unload)
        log(f"Post-F5 [полный экран] за {time.time() - t0:.2f} сек: {res}", kind="ai", monitor=idx)

        action = str(res.get("action", "not_found")).strip().lower()
        if action == "already_fullscreen":
            log("Плеер уже развёрнут на весь экран.", kind="ok", monitor=idx)
            return True

        if action == "click_fullscreen":
            coords = parse_bbox(res.get("bbox_2d"))
            if coords is not None:
                rx1, rx2 = sorted([coords[0], coords[2]])
                ry1, ry2 = sorted([coords[1], coords[3]])
                cy = (ry1 + ry2) / 2.0
                if (rx2 - rx1) <= 120.0 and (ry2 - ry1) <= 120.0 and cy >= 550.0:
                    if save_debug:
                        saved = save_debug_screenshot(
                            fs_img, coords, "fullscreen", max_files=max_debug_files
                        )
                        log(f"Скриншот клика (fullscreen) сохранён: {saved}", kind="info", monitor=idx)
                    click_x, click_y = bbox_to_click(coords, monitor)
                    pyautogui.moveTo(hover_x, hover_y)
                    _sleep_interruptible(0.25)
                    pyautogui.click(click_x, click_y)
                    log(f"Развернул плеер в полноэкранный режим в ({click_x}, {click_y})", kind="click", monitor=idx)
                    _sleep_interruptible(0.6)
                    return True
                log(
                    f"Неподходящая рамка для иконки полного экрана ({coords}) — пропускаю клик.",
                    kind="warn",
                    monitor=idx,
                )

        log("Кнопка полноэкранного режима не найдена — оставляю плеер в окне.", kind="info", monitor=idx)
        return False
    finally:
        pyautogui.moveTo(old_x, old_y)


def _try_click_post_reload(
    sct,
    monitor: dict,
    idx: int,
    img: Image.Image,
    res: dict,
    save_debug: bool,
    max_debug_files: int,
) -> tuple[bool, Image.Image, tuple[int, int] | None]:
    """Кликает по кнопке «Продолжить с ...» или Play после F5 и проверяет запуск видео."""
    answer = res.get("answer") or res.get("action")
    if is_forbidden_answer(answer):
        log(f"После F5 игнорирую кнопку отказа '{answer}'.", kind="warn", monitor=idx)
        return False, img, None

    coords = parse_bbox(res.get("bbox_2d"))
    if coords is None:
        log(f"После F5 некорректные координаты, не кликаю: {res.get('bbox_2d')}", kind="warn", monitor=idx)
        return False, img, None

    if save_debug:
        saved = save_debug_screenshot(img, coords, answer, max_files=max_debug_files)
        log(f"Скриншот клика (post-F5) сохранён: {saved}", kind="info", monitor=idx)

    click_x, click_y = bbox_to_click(coords, monitor)
    old_x, old_y = pyautogui.position()
    pyautogui.click(click_x, click_y)
    pyautogui.moveTo(old_x, old_y)
    label = "Продолжить с метки" if res.get("action") == "click_resume" else "Play"
    log(f"После F5 — кликнул [{label}] '{answer}' в ({click_x}, {click_y})", kind="click", monitor=idx)

    moving, img_after, _ = _check_video_moving(sct, monitor, settle_wait=5.0)
    if moving:
        log("После F5 видео успешно запустилось.", kind="ok", monitor=idx)
        return True, img_after, (click_x, click_y)
    return False, img_after, (click_x, click_y)


def recover_after_reload(
    sct,
    monitor: dict,
    idx: int,
    client: OpenAI,
    model_id: str,
    auto_unload: bool,
    save_debug: bool,
    max_debug_files: int,
    auto_fullscreen: bool = True,
    restore_focus: bool = True,
) -> bool:
    """Изолированный сценарий после F5:
    1) Ждёт стабилизации отрисовки страницы и всегда проверяет экран через ИИ.
    2) Ищет плеер на текущем экране, затем в два этапа: сначала вниз (до 3 шагов),
       если не найден или упёрлись в низ — наверх (до 6 шагов).
    3) Приоритетно нажимает «Продолжить с ...», при её отсутствии — кнопку Play.
    4) При auto_fullscreen=True разворачивает запущенный плеер обратно на весь экран."""
    prev_hwnd = get_foreground_window() if restore_focus else None
    try:
        return _recover_after_reload_impl(
            sct=sct,
            monitor=monitor,
            idx=idx,
            client=client,
            model_id=model_id,
            auto_unload=auto_unload,
            save_debug=save_debug,
            max_debug_files=max_debug_files,
            auto_fullscreen=auto_fullscreen,
        )
    finally:
        if restore_focus:
            restore_foreground_window(prev_hwnd)


def _recover_after_reload_impl(
    sct,
    monitor: dict,
    idx: int,
    client: OpenAI,
    model_id: str,
    auto_unload: bool,
    save_debug: bool,
    max_debug_files: int,
    auto_fullscreen: bool = True,
) -> bool:
    log("Обновляю страницу (F5) и жду загрузку плеера...", kind="warn", monitor=idx)
    trigger_page_reload(monitor)

    def maybe_fullscreen(point: tuple[int, int] | None, allow_hotkey: bool) -> None:
        if auto_fullscreen:
            enter_fullscreen(
                sct=sct,
                monitor=monitor,
                idx=idx,
                client=client,
                model_id=model_id,
                auto_unload=auto_unload,
                save_debug=save_debug,
                max_debug_files=max_debug_files,
                player_point=point,
                allow_hotkey_fallback=allow_hotkey,
            )

    cur_img = _wait_page_settled(sct, monitor, initial_wait=6.0, extra_checks=2)

    def inspect(img: Image.Image, stage_label: str, temp: float = 0.0) -> dict:
        t0 = time.time()
        res = ask_ai_post_reload(client, model_id, img, temperature=temp, auto_unload=auto_unload)
        log(f"Post-F5 [{stage_label}] за {time.time() - t0:.2f} сек: {res}", kind="ai", monitor=idx)
        return res

    def handle_action(img: Image.Image, res: dict, stage_label: str) -> str:
        """Возвращает 'done', 'abort' или 'continue'."""
        action = str(res.get("action", "not_found")).strip().lower()
        if action == "loading":
            # Плеер уже в кадре, но догружается — ждём на месте, не уходя скроллом
            for wait_try in range(1, 3):
                log(
                    f"После F5 плеер ещё прогружается — жду 4 сек ({wait_try}/2)...",
                    kind="info",
                    monitor=idx,
                )
                _sleep_interruptible(4.0)
                img = grab_screen(sct, monitor)
                res = inspect(img, f"{stage_label} · ожидание {wait_try}/2")
                action = str(res.get("action", "not_found")).strip().lower()
                if action != "loading":
                    break
            if action == "loading":
                log("Плеер всё ещё прогружается — проверю в следующем цикле.", kind="sleep", monitor=idx)
                return "abort"

        if action == "playing":
            log("После F5 плеер уже воспроизводит видео.", kind="ok", monitor=idx)
            maybe_fullscreen(None, allow_hotkey=False)
            return "done"
        if action == "abort":
            log("После F5 обнаружена заглушка/ошибка браузера — прекращаю поиск плеера.", kind="warn", monitor=idx)
            return "abort"
        if action in ("click_resume", "click_play"):
            ok, img_next, pt = _try_click_post_reload(
                sct, monitor, idx, img, res, save_debug, max_debug_files
            )
            if ok:
                maybe_fullscreen(pt, allow_hotkey=True)
                return "done"
            # Один быстрый дожим на том же месте (напр. первый клик закрыл оверлей или убрал «Продолжить с...»)
            log("После клика видео ещё не пошло — проверяю плеер ещё раз...", kind="warn", monitor=idx)
            res2 = inspect(img_next, "повтор после клика", temp=0.2)
            act2 = str(res2.get("action", "")).strip().lower()
            if act2 == "playing":
                log("После F5 плеер запустился.", kind="ok", monitor=idx)
                maybe_fullscreen(pt, allow_hotkey=True)
                return "done"
            if act2 in ("click_resume", "click_play"):
                ok2, _, pt2 = _try_click_post_reload(
                    sct, monitor, idx, img_next, res2, save_debug, max_debug_files
                )
                if ok2:
                    maybe_fullscreen(pt2 or pt, allow_hotkey=True)
                    return "done"
                return "abort"
            return "abort"
        return "continue"

    # Шаг 0: проверяем экран сразу после загрузки страницы через ИИ (без ложного авто-выхода по diff)
    status = handle_action(cur_img, inspect(cur_img, "текущий экран"), "текущий экран")
    if status != "continue":
        return status == "done"

    # Этап 1: прокрутка вниз (до 3 шагов; если страница внизу и не двигается — сразу к этапу 2)
    for step in range(1, 4):
        cur_img, moved = _scroll_monitor(sct, monitor, clicks=-600)
        if not moved:
            log("Достигнут низ страницы — перехожу к поиску плеера наверху.", kind="info", monitor=idx)
            break
        lbl = f"вниз {step}/3"
        status = handle_action(cur_img, inspect(cur_img, lbl), lbl)
        if status != "continue":
            return status == "done"

    # Этап 2: прокрутка наверх (до 6 шагов, чтобы перекрыть и начальный сдвиг, и этап вниз)
    for step in range(1, 7):
        cur_img, moved = _scroll_monitor(sct, monitor, clicks=700)
        if not moved:
            log("Достигнут верх страницы — плеер не найден.", kind="warn", monitor=idx)
            break
        lbl = f"вверх {step}/6"
        status = handle_action(cur_img, inspect(cur_img, lbl), lbl)
        if status != "continue":
            return status == "done"

    log("После F5 запустить плеер не удалось — продолжу наблюдение в обычном режиме.", kind="warn", monitor=idx)
    return False


# ════════════════════════════════════════════════════════════════
#  ДИСПЛЕИ · определение, таблица, выбор любого подмножества
# ════════════════════════════════════════════════════════════════
def print_monitors(physical: list[dict]) -> None:
    """Аккуратная таблица всех обнаруженных дисплеев (1, 2, 3, …)."""
    log(f"Обнаружено дисплеев: {len(physical)}", kind="info")
    print(_c(C.DIM, f"  {'№':<4}{'Разрешение':<14}{'Позиция':<18}Роль"))
    print(_c(C.DIM, "  " + "─" * 50))
    for i, m in enumerate(physical, start=1):
        res = f"{m['width']}×{m['height']}"
        pos = f"({m['left']}, {m['top']})"
        role = "основной" if (m["left"] == 0 and m["top"] == 0) else "дополнительный"
        num = _c(C.PINK, f"{i:<4}", bold=True)
        print(f"  {num}{res:<14}{pos:<18}{_c(C.SUB, role)}")
    print()


def parse_monitor_choice(raw: str, count: int) -> list[int]:
    """Разбирает ответ пользователя: '1,3' / '1 3' / Enter=все / мусор=все."""
    raw = raw.strip()
    if not raw:
        return list(range(1, count + 1))
    picked: list[int] = []
    bad: list[str] = []
    for tok in re.split(r"[,\s;]+", raw):
        if not tok:
            continue
        if tok.isdigit() and 1 <= int(tok) <= count:
            n = int(tok)
            if n not in picked:
                picked.append(n)
        else:
            bad.append(tok)
    if bad:
        log(f"Игнорирую неверные номера: {', '.join(bad)}", kind="warn")
    if not picked:
        log("Не распознал ни одного номера — отслеживаю все дисплеи.", kind="warn")
        return list(range(1, count + 1))
    return sorted(picked)


def choose_monitors(sct) -> list[int]:
    """Выбор дисплеев: один, несколько через запятую или все (Enter)."""
    physical = sct.monitors[1:]
    if len(physical) == 1:
        log("Один дисплей — отслеживаю его.", kind="info")
        return [1]
    print_monitors(physical)
    raw = input(_c(C.SUB, "  Какие дисплеи отслеживать? Номера через запятую (напр. 1,3), Enter — все: "))
    chosen = parse_monitor_choice(raw, len(physical))
    log(f"Отслеживаю дисплеи: {chosen}", kind="ok")
    return chosen


# ════════════════════════════════════════════════════════════════
#  СЕССИЯ И ГЛАВНОЕ МЕНЮ
# ════════════════════════════════════════════════════════════════
def run_session() -> None:
    _disable_quick_edit()
    banner()
    cfg = load_config(CONFIG_PATH)

    base_host = cfg["base_host"]
    check_interval = cfg["check_interval"]
    motion_sample_seconds = cfg["motion_sample_seconds"]
    recheck_false_interval = cfg["recheck_false_interval"]
    max_click_attempts = cfg["max_click_attempts"]
    auto_unload = cfg["auto_unload"]
    recover_player_errors = cfg["recover_player_errors"]
    stuck_reload_cycles = cfg["stuck_reload_cycles"]
    auto_fullscreen_after_reload = cfg["auto_fullscreen_after_reload"]
    fast_recheck_seconds = cfg["fast_recheck_seconds"]
    keep_screen_awake = cfg["keep_screen_awake"]
    restore_window_focus = cfg["restore_window_focus"]
    save_log_file = cfg["save_log_file"]
    save_debug = cfg["save_debug_screenshots"]
    max_debug_files = cfg["max_debug_files"]

    setup_file_logger(save_log_file, LOG_PATH)
    client = make_client(base_host)

    try:
        model_id = get_model_id(client, cfg["model_id"])
    except APIConnectionError:
        log(f"LM Studio не отвечает на {base_host}", kind="err")
        log("1. LM Studio → вкладка Developer → Status: Running", kind="warn")
        log("2. Порт сервера должен совпадать с base_host в настройках (у бота 1235, у LM Studio по умолчанию 1234)", kind="warn")
        log(f"3. Проверка в браузере: {base_host}/v1/models — должен показаться JSON", kind="info")
        setup_file_logger(False)
        return
    except RuntimeError as e:
        log(str(e), kind="err")
        log("Скачай модель в LM Studio (Discover) или поправь model_id в настройках [S].", kind="warn")
        setup_file_logger(False)
        return

    log(f"Подключено к LM Studio · модель: {model_id}", kind="ok")

    try:
        with mss.MSS() as sct:
            target_monitors = choose_monitors(sct)
            preset_name = detect_preset_name(cfg)
            fs_suffix = " + полный экран" if auto_fullscreen_after_reload else ""
            f5_desc = f"через {stuck_reload_cycles} цикл.{fs_suffix}" if stuck_reload_cycles > 0 else "выкл"
            log(f"Пресет: {preset_name} · пауза {check_interval} сек · быстрая перепроверка {min(check_interval, fast_recheck_seconds)} сек", kind="info")
            log(f"Перепроверка статики: каждые {recheck_false_interval} сек · попыток клика: {max_click_attempts} · F5 при сбое: {f5_desc}", kind="info")
            log(
                f"Выгрузка в 0 МБ: {'вкл' if auto_unload else 'выкл'} · "
                f"восстановление плеера: {'вкл' if recover_player_errors else 'выкл'} · "
                f"не гасить экран: {'вкл' if keep_screen_awake else 'выкл'} · "
                f"лог-файл: {'вкл' if save_log_file else 'выкл'}",
                kind="info",
            )
            log("Наблюдение запущено. Меню / настройки / выход: Ctrl+C.", kind="sleep")
            print()

            if keep_screen_awake:
                set_keep_awake(True)

            last_false_sig = {idx: None for idx in target_monitors}
            last_check_time = {idx: 0.0 for idx in target_monitors}
            stuck_cycles = {idx: 0 for idx in target_monitors}
            failed_error_btns: dict[int, list[str]] = {idx: [] for idx in target_monitors}
            reload_attempts = {idx: 0 for idx in target_monitors}
            last_reload_limit_time = {idx: 0.0 for idx in target_monitors}
            fast_recheck_left = {idx: 0 for idx in target_monitors}
            model_loaded = False

            while True:
                ai_used = False
                try:
                    sigs_before = {
                        idx: screen_signature(grab_screen(sct, sct.monitors[idx]))
                        for idx in target_monitors
                    }
                    _sleep_interruptible(motion_sample_seconds)

                    for idx in target_monitors:
                        monitor = sct.monitors[idx]
                        img_after = grab_screen(sct, monitor)
                        sig_after = screen_signature(img_after)

                        diff = float(np.mean(np.abs(sig_after - sigs_before[idx])))

                        if diff < 1.0:
                            is_recheck = False
                            if last_false_sig[idx] is not None:
                                if screens_similar(sig_after, last_false_sig[idx]):
                                    if (time.time() - last_check_time[idx]) < recheck_false_interval:
                                        continue
                                    is_recheck = True

                            current_img = img_after
                            current_sig = sig_after
                            cycle_stuck = False

                            spinner_detected = (
                                detect_spinner_motion(sigs_before[idx], sig_after)
                                or (recover_player_errors and probe_spinner_rgb(sct, monitor, img_after))
                            )

                            # Если рамка капчи отбракована — следующий запрос идёт по
                            # увеличенной обрезке центра экрана (при temperature=0 повтор
                            # того же кадра дал бы тот же самый ответ).
                            zoom_next = False

                            for attempt in range(1, max_click_attempts + 1):
                                temp = 0.0
                                zoom, zoom_next = zoom_next, False
                                tag = f" (попытка {attempt}/{max_click_attempts})" if attempt > 1 else ""
                                recheck_tag = " [перепроверка]" if is_recheck and attempt == 1 else ""
                                log(f"Экран замер — проверяю через ИИ{recheck_tag}{tag}...", kind="ai", monitor=idx)

                                t0 = time.time()
                                last_check_time[idx] = t0
                                ai_used = True
                                model_loaded = True

                                zoom_box = None
                                ai_img = current_img
                                if zoom:
                                    ai_img, zoom_box = crop_center_zoom(current_img)
                                    log("Повторный запрос по увеличенной области капчи.", kind="info", monitor=idx)

                                result = ask_ai(
                                    client,
                                    model_id,
                                    ai_img,
                                    temperature=temp,
                                    auto_unload=auto_unload,
                                    recover_player_errors=recover_player_errors,
                                    failed_buttons=failed_error_btns[idx],
                                )
                                if zoom_box and result.get("found") and result.get("bbox_2d") is not None:
                                    result["bbox_2d"] = remap_bbox_from_crop(result["bbox_2d"], zoom_box)
                                log(f"Ответ за {time.time() - t0:.2f} сек: {result}", kind="ai", monitor=idx)

                                if result.get("found"):
                                    event_type = result.get("type", "check")
                                    coords = parse_bbox(result.get("bbox_2d"))
                                    reject_reason: str | None = None
                                    was_split = False

                                    if coords is None:
                                        reject_reason = f"Некорректные координаты вне 0..1000, не кликаю: {result.get('bbox_2d')}"
                                    elif is_forbidden_answer(result.get("answer")):
                                        reject_reason = f"Игнорирую кнопку отказа '{result.get('answer')}', не кликаю."
                                    elif event_type == "check" and is_sequential_options(result.get("options")):
                                        reject_reason = f"Ряд {result.get('options')} похож на номера серий под плеером, а не на капчу — не кликаю."
                                    else:
                                        coords, was_split = resolve_button_bbox(
                                            result, coords, monitor["width"] / monitor["height"]
                                        )
                                        if coords is None:
                                            reject_reason = (
                                                f"Не удалось безопасно сопоставить кнопку '{result.get('answer')}' "
                                                f"с options {result.get('options')} (рамка не похожа на ряд из 4 кнопок) — не кликаю."
                                            )

                                    if reject_reason is not None:
                                        log(reject_reason, kind="warn", monitor=idx)
                                        if event_type == "check":
                                            zoom_next = True
                                        if attempt < max_click_attempts:
                                            continue
                                        if spinner_detected and recover_player_errors:
                                            log(
                                                "Ложный ответ отклонён, но в плеере замечен спиннер — считаю буферизацией.",
                                                kind="sleep",
                                                monitor=idx,
                                            )
                                            last_false_sig[idx] = None
                                            cycle_stuck = True
                                        else:
                                            last_false_sig[idx] = current_sig
                                        break

                                    if was_split:
                                        log(
                                            f"Рамка ряда принята — по индексу выбрал кнопку '{result.get('answer')}': {coords}",
                                            kind="info",
                                            monitor=idx,
                                        )

                                    if event_type == "check":
                                        opts = [_digits_only(o) for o in (result.get("options") or [])]
                                        ans_d = _digits_only(result.get("answer"))
                                        sel = opts.index(ans_d) if ans_d in opts else -1
                                        log(
                                            f"CAPTCHA: answer={result.get('answer')} options={result.get('options')} "
                                            f"index={sel} final_bbox={coords}",
                                            kind="info",
                                            monitor=idx,
                                        )

                                    if save_debug:
                                        saved = save_debug_screenshot(
                                            current_img,
                                            coords,
                                            result.get("answer"),
                                            max_files=max_debug_files,
                                        )
                                        log(f"Скриншот клика сохранён: {saved}", kind="info", monitor=idx)

                                    click_x, click_y = bbox_to_click(coords, monitor)
                                    prev_hwnd = get_foreground_window() if restore_window_focus else None
                                    old_x, old_y = pyautogui.position()
                                    pyautogui.click(click_x, click_y)
                                    pyautogui.moveTo(old_x, old_y)
                                    if restore_window_focus:
                                        restore_foreground_window(prev_hwnd)
                                    action_prefix = "Ошибка плеера — кликнул" if event_type == "player_error" else "Кликнул"
                                    log(f"{action_prefix} по '{result.get('answer')}' в ({click_x}, {click_y})", kind="click", monitor=idx)
                                    last_false_sig[idx] = None

                                    settle_wait = 5.0 if event_type == "player_error" else 2.0
                                    moving, img_c2, sig_c2 = _check_video_moving(sct, monitor, settle_wait=settle_wait)
                                    if moving:
                                        log("Видео пошло дальше.", kind="ok", monitor=idx)
                                        stuck_cycles[idx] = 0
                                        failed_error_btns[idx].clear()
                                        fast_recheck_left[idx] = FAST_RECHECK_CYCLES
                                        break

                                    if event_type == "player_error" and result.get("answer"):
                                        btn_name = str(result.get("answer")).strip()
                                        if btn_name and btn_name not in failed_error_btns[idx]:
                                            failed_error_btns[idx].append(btn_name)

                                    if attempt < max_click_attempts:
                                        log("После клика экран всё ещё замер — пробую ещё раз...", kind="warn", monitor=idx)
                                        current_img = img_c2
                                        current_sig = sig_c2
                                    else:
                                        log(
                                            "После последней попытки экран всё ещё замер — проверю в следующем цикле.",
                                            kind="warn",
                                            monitor=idx,
                                        )
                                        if event_type == "player_error":
                                            cycle_stuck = True
                                elif result.get("loading"):
                                    log(
                                        "Плеер загружает серию (буферизация) — не вмешиваюсь, проверю в следующем цикле.",
                                        kind="sleep",
                                        monitor=idx,
                                    )
                                    last_false_sig[idx] = None
                                    cycle_stuck = True
                                    break
                                elif result.get("offline"):
                                    log(
                                        "Обнаружена ошибка сети / заглушка браузера — жду восстановления и перезагружу страницу.",
                                        kind="warn",
                                        monitor=idx,
                                    )
                                    last_false_sig[idx] = None
                                    cycle_stuck = True
                                    break
                                elif spinner_detected and recover_player_errors:
                                    log(
                                        "Замечен крутящийся спиннер в плеере — считаю буферизацией, проверю в следующем цикле.",
                                        kind="sleep",
                                        monitor=idx,
                                    )
                                    last_false_sig[idx] = None
                                    cycle_stuck = True
                                    break
                                else:
                                    last_false_sig[idx] = current_sig
                                    stuck_cycles[idx] = 0
                                    break

                            if cycle_stuck:
                                stuck_cycles[idx] += 1
                                if (
                                    recover_player_errors
                                    and stuck_reload_cycles > 0
                                    and stuck_cycles[idx] >= stuck_reload_cycles
                                ):
                                    if reload_attempts[idx] >= MAX_RELOADS_PER_STUCK:
                                        now_ts = time.time()
                                        if last_reload_limit_time[idx] == 0.0:
                                            last_reload_limit_time[idx] = now_ts
                                            log(
                                                f"Лимит перезагрузок F5 ({MAX_RELOADS_PER_STUCK}) исчерпан — подожду {RELOAD_COOLDOWN_SECONDS // 60} мин и попробую снова.",
                                                kind="warn",
                                                monitor=idx,
                                            )
                                        elif (now_ts - last_reload_limit_time[idx]) >= RELOAD_COOLDOWN_SECONDS:
                                            log(
                                                "Пауза после лимита F5 завершена — пробую восстановить просмотр снова.",
                                                kind="info",
                                                monitor=idx,
                                            )
                                            reload_attempts[idx] = 0
                                            last_reload_limit_time[idx] = 0.0

                                    if reload_attempts[idx] < MAX_RELOADS_PER_STUCK:
                                        reload_attempts[idx] += 1
                                        log(
                                            f"Сбой/буферизация {stuck_cycles[idx]} цикла подряд — запускаю восстановление через F5 ({reload_attempts[idx]}/{MAX_RELOADS_PER_STUCK}).",
                                            kind="warn",
                                            monitor=idx,
                                        )
                                        stuck_cycles[idx] = 0
                                        failed_error_btns[idx].clear()
                                        ai_used = True
                                        model_loaded = True
                                        recovered = recover_after_reload(
                                            sct=sct,
                                            monitor=monitor,
                                            idx=idx,
                                            client=client,
                                            model_id=model_id,
                                            auto_unload=auto_unload,
                                            save_debug=save_debug,
                                            max_debug_files=max_debug_files,
                                            auto_fullscreen=auto_fullscreen_after_reload,
                                            restore_focus=restore_window_focus,
                                        )
                                        fast_recheck_left[idx] = FAST_RECHECK_CYCLES
                                        if recovered:
                                            last_false_sig[idx] = None
                                            reload_attempts[idx] = 0
                                            last_reload_limit_time[idx] = 0.0
                        else:
                            # Экран нормально движется — сбрасываем все счётчики зависаний
                            last_false_sig[idx] = None
                            stuck_cycles[idx] = 0
                            failed_error_btns[idx].clear()
                            reload_attempts[idx] = 0
                            last_reload_limit_time[idx] = 0.0

                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    log(f"Ошибка цикла: {e}. Продолжаю работу через {check_interval} сек...", kind="err")
                finally:
                    if auto_unload and model_loaded:
                        if should_keep_model_warm(stuck_cycles, fast_recheck_left):
                            if ai_used:
                                log(
                                    "Оставляю модель в памяти на время быстрой перепроверки / восстановления.",
                                    kind="lm",
                                )
                        else:
                            unload_model(base_host, model_id)
                            model_loaded = False

                if any(fast_recheck_left[idx] > 0 for idx in target_monitors):
                    for idx in target_monitors:
                        if fast_recheck_left[idx] > 0:
                            fast_recheck_left[idx] -= 1
                    sleep_for = min(check_interval, fast_recheck_seconds)
                else:
                    sleep_for = check_interval

                _sleep_interruptible(sleep_for)
    finally:
        if auto_unload and locals().get("model_loaded"):
            unload_model(base_host, model_id)
        set_keep_awake(False)
        setup_file_logger(False)


def parse_action(raw: str) -> str:
    """Разбирает выбор в меню после паузы/ошибки: restart / settings / presets / welcome / exit."""
    choice = raw.strip().lower()
    if choice in ("r", "к", "1"):
        return "restart"
    if choice in ("s", "ы", "н", "2"):
        return "settings"
    if choice in ("p", "з", "3"):
        return "presets"
    if choice in ("b", "и", "h", "р"):
        return "welcome"
    return "exit"


def ask_action() -> str:
    """Показывает компактное меню: Перезапустить / Настройки / Пресеты / Выход."""
    _flush_console_input()
    print()
    prompt = (
        "  "
        + _c(C.GREEN, "[R]", bold=True) + _c(C.SUB, " Перезапустить  ·  ")
        + _c(C.MAUVE, "[S]", bold=True) + _c(C.SUB, " Настройки  ·  ")
        + _c(C.TEAL, "[P]", bold=True) + _c(C.SUB, " Пресеты  ·  ")
        + _c(C.DIM, "[Enter]") + _c(C.SUB, " Выход: ")
    )
    started = time.monotonic()
    is_tty = bool(getattr(sys.stdin, "isatty", None) and sys.stdin.isatty())
    for _ in range(3):
        try:
            raw = input(prompt)
            return parse_action(raw)
        except KeyboardInterrupt:
            # Игнорируем дребезг повторного Ctrl+C в первые 0.6 сек
            if is_tty and (time.monotonic() - started) < 0.6:
                time.sleep(0.15)
                _flush_console_input()
                continue
            return "exit"
        except EOFError:
            # На Windows отложенный CTRL_C_EVENT иногда даёт ложный EOFError
            if is_tty and (time.monotonic() - started) < 0.4:
                time.sleep(0.15)
                _flush_console_input()
                continue
            return "exit"
    return "exit"


def main() -> None:
    args = sys.argv[1:]
    if any(a in ("--version", "-v") for a in args):
        print(f"Nezuko v{__version__}")
        return

    screen = "run" if "--start" in args else "welcome"
    notice: tuple[str, str] | None = None

    while True:
        if screen == "welcome":
            action, notice = welcome_screen(CONFIG_PATH, notice=notice)
            if action == "start":
                clear_screen()
                screen = "run"
            elif action == "settings":
                screen = "settings"
            elif action == "presets":
                cfg = load_config(CONFIG_PATH, silent=True)
                _, notice = _presets_screen(cfg, CONFIG_PATH)
                screen = "welcome"
            else:
                log("Выход.", kind="sleep")
                break
            continue

        if screen == "settings":
            action = settings_menu(CONFIG_PATH)
            if action == "start":
                clear_screen()
                screen = "run"
            elif action == "welcome":
                screen = "welcome"
            else:
                log("Выход.", kind="sleep")
                break
            continue

        try:
            run_session()
        except KeyboardInterrupt:
            print()
            log("Незуко вернулась в коробку.", kind="sleep")
            time.sleep(0.15)
            _flush_console_input()
        except Exception as e:
            log(f"Неожиданная ошибка: {e}", kind="err")

        action = ask_action()
        if action == "restart":
            clear_screen()
            screen = "run"
        elif action == "settings":
            screen = "settings"
        elif action == "presets":
            cfg = load_config(CONFIG_PATH, silent=True)
            _, notice = _presets_screen(cfg, CONFIG_PATH)
            screen = "welcome"
        elif action == "welcome":
            screen = "welcome"
        else:
            log("Выход.", kind="sleep")
            break


if __name__ == "__main__":
    main()
