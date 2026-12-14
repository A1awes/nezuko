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
import os
import re
import sys
import time
import urllib.request
from datetime import datetime

# ── сторонние зависимости ───────────────────────────────────────────
import httpx
import mss
import numpy as np
import pyautogui
from openai import APIConnectionError, OpenAI
from PIL import Image, ImageDraw

__version__ = "1.1.1"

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

DEFAULT_CONFIG: dict = {
    "model_id": "qwen3-vl-4b-instruct",   # точное имя модели в LM Studio
    "base_host": "http://localhost:1235", # адрес локального сервера LM Studio
    "check_interval": 60,                 # пауза между проверками экрана, сек (60 = 1 мин, 300 = 5 мин)
    "motion_sample_seconds": 3,           # окно сравнения кадров на движение, сек
    "recheck_false_interval": 900,        # перепроверка статичного кадра после False, сек (900 = 15 мин)
    "max_click_attempts": 2,              # попыток клика подряд, если экран остался замершим
    "auto_unload": True,                  # True = сразу выгружать модель в 0 МБ после проверки
    "recover_player_errors": True,        # True = восстанавливать упавший плеер (переподключение / выход из полноэкрана)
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
   На цифрах могут быть мелкие визуальные помехи и штрихи — игнорируй их.
   - Прочитай целевое число из задания ("Нажмите на число ...") — запиши в "answer".
   - Прочитай слева направо ВСЕ кнопки с вариантами ответа в ряду (НЕ верхнее число-подсказку и НЕ "Хватит на сегодня") — запиши в "options".
   - Верни bbox_2d ТОЛЬКО ОДНОЙ совпавшей кнопки (НЕ обводи весь ряд из 4 кнопок целиком):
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
   Всплывающее окно с заданием нажать на конкретное число из ряда кнопок. На цифрах могут быть мелкие визуальные помехи — игнорируй их.
   - Прочитай целевое число из задания ("Нажмите на число ...") в "answer".
   - Перечисли слева направо все кнопки с вариантами ответа в "options" (НЕ верхнее число-подсказку и НЕ "Хватит на сегодня").
   - Верни bbox_2d ТОЛЬКО ОДНОЙ совпавшей кнопки (НЕ обводи весь ряд из 4 кнопок целиком):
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
   Кнопок ошибки и окна проверки НЕТ, экран чёрный или тёмный, и виден индикатор загрузки (крутится колёсико, спиннер, полоса буферизации или надпись "Загрузка...").
   Плеер сам пытается запустить серию — вмешиваться НЕ нужно. Верни строго:
   {"found": false, "loading": true}

5) Во всех остальных случаях (просто тёмный кадр, титры, обычный сайт, рабочий стол или обычная пауза без всплывающего окна, ошибки и загрузки) верни строго:
{"found": false}

Координаты bbox_2d строго в шкале от 0 до 1000. Не пиши ничего, кроме валидного JSON."""

PROMPT = PROMPT_FULL


def build_prompt(recover_player_errors: bool = True, failed_button: str | None = None) -> str:
    """Формирует промпт с учётом режима восстановления плеера и предыдущей неудачной попытки."""
    if not recover_player_errors:
        return PROMPT_CHECK
    if failed_button:
        return (
            PROMPT_FULL
            + f'\n\nВажно: предыдущий клик по кнопке "{failed_button}" ещё не запустил видео. '
            "Если кнопка пропала и сейчас идёт загрузка (чёрный экран с колёсиком загрузки без кнопок ошибки), "
            'НЕ вмешивайся и верни {"found": false, "loading": true}. '
            "Если ошибка с кнопками осталась: выбери другую подходящую кнопку (например, «Выйти из полноэкранного режима»), "
            "а если кнопка одна — нажми её повторно."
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


def log(msg: str, kind: str = "info", monitor: int | None = None) -> None:
    """Единая строка лога: [время] [M<n>] иконка сообщение."""
    ts = _c(C.DIM, f"[{datetime.now():%H:%M:%S}]")
    tag = f" {_c(C.BLUE, f'[M{monitor}]')}" if monitor is not None else ""
    body = _c(_TONE.get(kind, C.TEXT), f"{_ICON.get(kind, '·')} {msg}",
              bold=kind in ("click", "err"))
    print(f"{ts}{tag} {body}", flush=True)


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
        min_val = 0 if key == "max_debug_files" else 1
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
        min_val = 0 if key == "max_debug_files" else 1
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


def resolve_button_bbox(result: dict, coords: list[float]) -> tuple[list[float] | None, bool]:
    """Страховка для числовой проверки (type='check'):
    если модель обвела весь ряд кнопок вместо одной (ширина >= 2.8 * высоты),
    делит ряд по options (сравнивая по цифрам) и вырезает нужную кнопку.
    Если ряд числовой, но разделить его не удалось — возвращает (None, False),
    чтобы не кликать в пустой зазор. Кнопки 'continue' и 'player_error' не трогает."""
    if result.get("type", "check") != "check":
        return coords, False

    x1, y1, x2, y2 = coords
    rx1, rx2 = sorted([x1, x2])
    ry1, ry2 = sorted([y1, y2])
    width = rx2 - rx1
    height = ry2 - ry1

    if height <= 0 or width / height < 2.8:
        return coords, False

    ans_digits = _digits_only(result.get("answer"))
    if not ans_digits:
        # Текстовая кнопка (напр. модель пометила «Продолжить просмотр» как check) — не режем и не блокируем
        return coords, False

    options = result.get("options")
    if isinstance(options, list) and len(options) >= 2:
        norm_opts = [_digits_only(o) for o in options]
        if all(norm_opts) and ans_digits in norm_opts:
            idx = norm_opts.index(ans_digits)
            slot_w = width / len(norm_opts)
            sx1 = rx1 + idx * slot_w
            sx2 = sx1 + slot_w
            return [round(sx1, 1), ry1, round(sx2, 1), ry2], True

    # Числовая проверка, но широкая рамка на весь ряд и разделить её не удалось
    return None, False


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

def ask_ai(
    client: OpenAI,
    model_id: str,
    img: Image.Image,
    temperature: float = 0.0,
    auto_unload: bool = True,
    recover_player_errors: bool = True,
    failed_button: str | None = None,
) -> dict:
    b64 = encode_image(img)
    prompt_text = build_prompt(
        recover_player_errors=recover_player_errors,
        failed_button=failed_button,
    )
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
        kwargs["extra_body"] = {"ttl": 60}

    response = client.chat.completions.create(**kwargs)
    return parse_ai_response(response.choices[0].message.content or "")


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
    save_debug = cfg["save_debug_screenshots"]
    max_debug_files = cfg["max_debug_files"]

    client = make_client(base_host)

    try:
        model_id = get_model_id(client, cfg["model_id"])
    except APIConnectionError:
        log(f"LM Studio не отвечает на {base_host}", kind="err")
        log("1. LM Studio → вкладка Developer → Status: Running", kind="warn")
        log("2. Порт сервера должен совпадать с base_host в настройках (у бота 1235, у LM Studio по умолчанию 1234)", kind="warn")
        log(f"3. Проверка в браузере: {base_host}/v1/models — должен показаться JSON", kind="info")
        return
    except RuntimeError as e:
        log(str(e), kind="err")
        log("Скачай модель в LM Studio (Discover) или поправь model_id в настройках [S].", kind="warn")
        return

    log(f"Подключено к LM Studio · модель: {model_id}", kind="ok")

    with mss.MSS() as sct:
        target_monitors = choose_monitors(sct)
        preset_name = detect_preset_name(cfg)
        log(f"Пресет: {preset_name} · пауза {check_interval} сек · окно движения {motion_sample_seconds} сек", kind="info")
        log(f"Перепроверка статики: каждые {recheck_false_interval} сек · попыток клика: {max_click_attempts}", kind="info")
        log(
            f"Выгрузка в 0 МБ: {'вкл' if auto_unload else 'выкл'} · "
            f"восстановление плеера: {'вкл' if recover_player_errors else 'выкл'} · "
            f"debug-скриншоты: {'вкл' if save_debug else 'выкл'}",
            kind="info",
        )
        log("Наблюдение запущено. Меню / настройки / выход: Ctrl+C.", kind="sleep")
        print()

        last_false_sig = {idx: None for idx in target_monitors}
        last_check_time = {idx: 0.0 for idx in target_monitors}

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
                            same = float(np.mean(np.abs(sig_after - last_false_sig[idx]))) < 1.5
                            if same:
                                if (time.time() - last_check_time[idx]) < recheck_false_interval:
                                    continue
                                is_recheck = True

                        current_img = img_after
                        current_sig = sig_after
                        failed_error_btn: str | None = None

                        for attempt in range(1, max_click_attempts + 1):
                            temp = 0.3 if (is_recheck or attempt > 1) else 0.0
                            tag = f" (попытка {attempt}/{max_click_attempts})" if attempt > 1 else ""
                            recheck_tag = " [перепроверка]" if is_recheck and attempt == 1 else ""
                            log(f"Экран замер — проверяю через ИИ{recheck_tag}{tag}...", kind="ai", monitor=idx)

                            t0 = time.time()
                            last_check_time[idx] = t0
                            ai_used = True

                            result = ask_ai(
                                client,
                                model_id,
                                current_img,
                                temperature=temp,
                                auto_unload=auto_unload,
                                recover_player_errors=recover_player_errors,
                                failed_button=failed_error_btn,
                            )
                            log(f"Ответ за {time.time() - t0:.2f} сек: {result}", kind="ai", monitor=idx)

                            if result.get("found"):
                                event_type = result.get("type", "check")
                                coords = parse_bbox(result.get("bbox_2d"))
                                if coords is None:
                                    log(
                                        f"Некорректные координаты вне 0..1000, не кликаю: {result.get('bbox_2d')}",
                                        kind="warn",
                                        monitor=idx,
                                    )
                                    if attempt < max_click_attempts:
                                        continue
                                    last_false_sig[idx] = current_sig
                                    break

                                if is_forbidden_answer(result.get("answer")):
                                    log(
                                        f"Игнорирую кнопку отказа '{result.get('answer')}', не кликаю.",
                                        kind="warn",
                                        monitor=idx,
                                    )
                                    if attempt < max_click_attempts:
                                        continue
                                    last_false_sig[idx] = current_sig
                                    break

                                coords, was_split = resolve_button_bbox(result, coords)
                                if coords is None:
                                    log(
                                        f"Слишком широкая рамка для '{result.get('answer')}', не удалось разделить ряд — повторяю запрос.",
                                        kind="warn",
                                        monitor=idx,
                                    )
                                    if attempt < max_click_attempts:
                                        continue
                                    last_false_sig[idx] = current_sig
                                    break
                                if was_split:
                                    log(
                                        f"Модель обвела весь ряд — вырезал нужную кнопку '{result.get('answer')}': {coords}",
                                        kind="warn",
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
                                old_x, old_y = pyautogui.position()
                                pyautogui.click(click_x, click_y)
                                pyautogui.moveTo(old_x, old_y)
                                action_prefix = "Ошибка плеера — кликнул" if event_type == "player_error" else "Кликнул"
                                log(f"{action_prefix} по '{result.get('answer')}' в ({click_x}, {click_y})", kind="click", monitor=idx)
                                last_false_sig[idx] = None

                                # Даём плееру больше времени на переподключение и буферизацию при ошибке
                                settle_wait = 5 if event_type == "player_error" else 2
                                _sleep_interruptible(settle_wait)
                                sig_c1 = screen_signature(grab_screen(sct, monitor))
                                _sleep_interruptible(2)
                                img_c2 = grab_screen(sct, monitor)
                                sig_c2 = screen_signature(img_c2)
                                if float(np.mean(np.abs(sig_c2 - sig_c1))) >= 1.0:
                                    log("Видео пошло дальше.", kind="ok", monitor=idx)
                                    break

                                if event_type == "player_error" and result.get("answer"):
                                    failed_error_btn = str(result.get("answer"))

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
                            elif result.get("loading"):
                                log(
                                    "Плеер загружает серию (буферизация) — не вмешиваюсь, проверю в следующем цикле.",
                                    kind="sleep",
                                    monitor=idx,
                                )
                                last_false_sig[idx] = None
                                break
                            else:
                                last_false_sig[idx] = current_sig
                                break
                    else:
                        last_false_sig[idx] = None

            except KeyboardInterrupt:
                raise
            except Exception as e:
                log(f"Ошибка цикла: {e}. Продолжаю работу через {check_interval} сек...", kind="err")
            finally:
                if auto_unload and ai_used:
                    unload_model(base_host, model_id)

            _sleep_interruptible(check_interval)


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
