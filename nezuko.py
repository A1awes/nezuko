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

Всё локально: скриншоты не покидают компьютер. Зависимости: mss, numpy,
pyautogui, pillow, openai. Поддержка любого числа дисплеев (1, 2, 3, …).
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
import mss
import numpy as np
import pyautogui
from openai import APIConnectionError, OpenAI
from PIL import Image, ImageDraw

__version__ = "1.0.0"


# ════════════════════════════════════════════════════════════════
#  НАСТРОЙКИ · все крутилки в одном месте
# ════════════════════════════════════════════════════════════════
MODEL_ID = "qwen3-vl-4b-instruct"  # точное имя модели в LM Studio (lmstudio-community/Qwen3-VL-4B-Instruct-GGUF)
CHECK_INTERVAL = 60                # пауза между проверками экрана, сек (60 = 1 мин, 300 = 5 мин)
MOTION_SAMPLE_SECONDS = 3          # сколько секунд сравнивать кадры на движение
RECHECK_FALSE_INTERVAL = 900       # раз в сколько секунд перепроверять статичный кадр после False (900 = 15 мин)
MAX_CLICK_ATTEMPTS = 2             # сколько раз пробовать кликнуть, если экран остался замершим
AUTO_UNLOAD = True                 # True = сразу выгружать модель в 0 МБ после проверки
SAVE_DEBUG_SCREENSHOTS = True      # True = сохранять скриншоты с точкой клика в папку debug_clicks
MAX_DEBUG_FILES = 30               # сколько последних скриншотов хранить в debug_clicks

BASE_HOST = "http://localhost:1235"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEBUG_DIR = os.path.join(SCRIPT_DIR, "debug_clicks")


# ════════════════════════════════════════════════════════════════
#  КОНСОЛЬНЫЙ ИНТЕРФЕЙС · пастель Catppuccin, без новых зависимостей
# ════════════════════════════════════════════════════════════════
class C:
    """Палитра (truecolor ANSI)."""
    PINK = "245;194;231"; MAUVE = "203;166;247"; GREEN = "166;227;161"
    YELLOW = "249;226;175"; RED = "243;139;168"; BLUE = "137;180;250"
    TEAL = "148;226;213"; TEXT = "205;214;244"; SUB = "166;173;200"; DIM = "108;112;134"


def _enable_ansi() -> bool:
    """Включает ANSI-цвета в консоли Windows и проверяет, что вывод — терминал."""
    if os.name == "nt":
        try:
            k = ctypes.windll.kernel32
            h = k.GetStdHandle(-11)
            mode = ctypes.c_uint32()
            if k.GetConsoleMode(h, ctypes.byref(mode)):
                k.SetConsoleMode(h, mode.value | 0x0004)
        except Exception:
            pass
    isatty = getattr(sys.stdout, "isatty", None)
    return bool(isatty and isatty()) and os.environ.get("NO_COLOR") is None


USE_COLOR = _enable_ansi()


def _c(rgb: str, s: str, bold: bool = False) -> str:
    if not USE_COLOR:
        return s
    return f"\x1b[{'1;' if bold else ''}38;2;{rgb}m{s}\x1b[0m"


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
    box = ["┌─────────────┐", "│   z  Z  z   │", "│   ( -.- )   │",
           "│    /|\\      │", "└─────────────┘"]
    print()
    for ln in box:
        print("   " + _c(C.DIM, ln))
    print("   " + _c(C.PINK, "N E Z U K O", bold=True) + _c(C.DIM, f"  ·  v{__version__}"))
    print("   " + _c(C.SUB, "спит в коробке · просыпается, когда нужна"))
    print("   " + _c(C.DIM, "локальный страж проверки «Вы ещё смотрите?»"))
    print()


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

client = OpenAI(base_url=f"{BASE_HOST}/v1", api_key="lm-studio", timeout=120, max_retries=1)

PROMPT = """Посмотри на скриншот экрана.
Есть ли на экране всплывающее окно проверки вроде "Вы ещё смотрите?" с заданием нажать на определённое число или кнопку?

Если ТАКОГО ОКНА НЕТ, верни строго:
{"found": false}

Если ОКНО ЕСТЬ:
1. Прочитай, какое число нужно нажать.
2. Найди в нижнем ряду кнопок с вариантами ответа именно ту кнопку, на которой написано это число (НЕ верхнее число-подсказку).
3. Верни строго JSON с координатами этой кнопки в шкале от 0 до 1000:
{"found": true, "answer": "51", "bbox_2d": [x1, y1, x2, y2]}

Не пиши ничего, кроме валидного JSON."""


# ════════════════════════════════════════════════════════════════
#  LM STUDIO · подключение, поиск модели, выгрузка из памяти
# ════════════════════════════════════════════════════════════════

def get_model_id() -> str:
    models = client.models.list().data
    target = MODEL_ID.lower()

    for m in models:
        low = m.id.lower()
        if low == target or low.endswith(f"/{target}"):
            return m.id
    for m in models:
        low = m.id.lower()
        if low.startswith(target) or f"/{target}" in low:
            return m.id

    all_ids = [m.id for m in models]
    raise RuntimeError(f"Модель '{MODEL_ID}' не найдена. Сервер видит только: {all_ids}")


def unload_model(model_id: str) -> None:
    """Выгружает из памяти LM Studio только инстансы указанной модели."""
    target = model_id.lower()
    instance_ids = []
    try:
        with urllib.request.urlopen(f"{BASE_HOST}/api/v1/models", timeout=5) as resp:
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
                f"{BASE_HOST}/api/v1/models/unload",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10):
                pass
            log(f"Модель '{inst_id}' выгружена из памяти.", kind="lm")
        except Exception as e:
            log(f"Не удалось выгрузить '{inst_id}': {e}", kind="warn")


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
    max_files: int = MAX_DEBUG_FILES,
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


def save_debug_screenshot(img: Image.Image, bbox: list[float], answer) -> str:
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

    safe_answer = re.sub(r"[^0-9A-Za-zА-Яа-я_-]", "", str(answer)) or "unknown"
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    filepath = os.path.join(DEBUG_DIR, f"click_{stamp}_ans-{safe_answer}.jpg")
    debug_img.save(filepath, format="JPEG", quality=90)
    cleanup_debug_screenshots()
    return filepath


# ════════════════════════════════════════════════════════════════
#  AI · запрос к локальной vision-модели
# ════════════════════════════════════════════════════════════════

def ask_ai(model_id: str, img: Image.Image, temperature: float = 0.0) -> dict:
    b64 = encode_image(img)
    kwargs: dict = {
        "model": model_id,
        "temperature": temperature,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    },
                ],
            }
        ],
    }
    # Страховочный TTL отправляем только в режиме автовыгрузки;
    # при AUTO_UNLOAD=False модель остаётся в памяти без принудительного сброса.
    if AUTO_UNLOAD:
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
#  ОСНОВНОЙ ЦИКЛ
# ════════════════════════════════════════════════════════════════
def main() -> None:
    banner()
    try:
        model_id = get_model_id()
    except APIConnectionError:
        log(f"LM Studio не отвечает на {BASE_HOST}", kind="err")
        log("1. LM Studio → вкладка Developer → Status: Running", kind="warn")
        log("2. Порт сервера должен совпадать с BASE_HOST (у бота 1235, у LM Studio по умолчанию 1234)", kind="warn")
        log(f"3. Проверка в браузере: {BASE_HOST}/v1/models — должен показаться JSON", kind="info")
        return
    except RuntimeError as e:
        log(str(e), kind="err")
        log("Скачай модель в LM Studio (Discover) и проверь MODEL_ID в начале файла.", kind="warn")
        return
    log(f"Подключено к LM Studio · модель: {model_id}", kind="ok")

    with mss.mss() as sct:
        target_monitors = choose_monitors(sct)
        log(f"Пауза между проверками: {CHECK_INTERVAL} сек · окно движения {MOTION_SAMPLE_SECONDS} сек", kind="info")
        log(f"Перепроверка статики: каждые {RECHECK_FALSE_INTERVAL} сек · попыток клика: {MAX_CLICK_ATTEMPTS}", kind="info")
        log(f"Выгрузка в 0 МБ: {'вкл' if AUTO_UNLOAD else 'выкл'} · debug-скриншоты: {'вкл' if SAVE_DEBUG_SCREENSHOTS else 'выкл'}", kind="info")
        log("Наблюдение запущено. Выход: Ctrl+C · экстренный стоп: мышь в левый верхний угол.", kind="sleep")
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
                time.sleep(MOTION_SAMPLE_SECONDS)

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
                                if (time.time() - last_check_time[idx]) < RECHECK_FALSE_INTERVAL:
                                    continue
                                is_recheck = True

                        current_img = img_after
                        current_sig = sig_after

                        for attempt in range(1, MAX_CLICK_ATTEMPTS + 1):
                            temp = 0.3 if (is_recheck or attempt > 1) else 0.0
                            tag = f" (попытка {attempt}/{MAX_CLICK_ATTEMPTS})" if attempt > 1 else ""
                            recheck_tag = " [перепроверка]" if is_recheck and attempt == 1 else ""
                            log(f"Экран замер — проверяю через ИИ{recheck_tag}{tag}...", kind="ai", monitor=idx)

                            t0 = time.time()
                            last_check_time[idx] = t0
                            ai_used = True

                            result = ask_ai(model_id, current_img, temperature=temp)
                            log(f"Ответ за {time.time() - t0:.2f} сек: {result}", kind="ai", monitor=idx)

                            if result.get("found"):
                                coords = parse_bbox(result.get("bbox_2d"))
                                if coords is None:
                                    log(
                                        f"Некорректные координаты вне 0..1000, не кликаю: {result.get('bbox_2d')}",
                                        kind="warn",
                                        monitor=idx,
                                    )
                                    if attempt < MAX_CLICK_ATTEMPTS:
                                        continue
                                    last_false_sig[idx] = current_sig
                                    break

                                if SAVE_DEBUG_SCREENSHOTS:
                                    saved = save_debug_screenshot(current_img, coords, result.get("answer"))
                                    log(f"Скриншот клика сохранён: {saved}", kind="info", monitor=idx)

                                click_x, click_y = bbox_to_click(coords, monitor)
                                old_x, old_y = pyautogui.position()
                                pyautogui.click(click_x, click_y)
                                pyautogui.moveTo(old_x, old_y)
                                log(f"Кликнул по '{result.get('answer')}' в ({click_x}, {click_y})", kind="click", monitor=idx)
                                last_false_sig[idx] = None

                                # Проверяем, пошло ли видео после клика (пока модель ещё загружена)
                                time.sleep(2)
                                sig_c1 = screen_signature(grab_screen(sct, monitor))
                                time.sleep(2)
                                img_c2 = grab_screen(sct, monitor)
                                sig_c2 = screen_signature(img_c2)
                                if float(np.mean(np.abs(sig_c2 - sig_c1))) >= 1.0:
                                    log("Видео пошло дальше.", kind="ok", monitor=idx)
                                    break

                                if attempt < MAX_CLICK_ATTEMPTS:
                                    log("После клика экран всё ещё замер — пробую ещё раз...", kind="warn", monitor=idx)
                                    current_img = img_c2
                                    current_sig = sig_c2
                                else:
                                    log(
                                        "После последней попытки экран всё ещё замер — проверю в следующем цикле.",
                                        kind="warn",
                                        monitor=idx,
                                    )
                            else:
                                last_false_sig[idx] = current_sig
                                break
                    else:
                        last_false_sig[idx] = None

            except pyautogui.FailSafeException:
                log("Failsafe: мышь в углу экрана — Незуко возвращается в коробку.", kind="sleep")
                return
            except Exception as e:
                log(f"Ошибка цикла: {e}. Продолжаю работу через {CHECK_INTERVAL} сек...", kind="err")
            finally:
                if AUTO_UNLOAD and ai_used:
                    unload_model(model_id)

            time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print()
        log("Незуко вернулась в коробку. Бот остановлен.", kind="sleep")
