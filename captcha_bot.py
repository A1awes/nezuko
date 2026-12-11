import base64
import ctypes
import io
import json
import os
import re
import time
import urllib.request
from datetime import datetime

import mss
import numpy as np
import pyautogui
from openai import OpenAI
from PIL import Image, ImageDraw

# --- НАСТРОЙКИ ---
MODEL_ID = "qwen3-vl-4b-instruct"  # точное имя модели в LM Studio (lmstudio-community/Qwen3-VL-4B-Instruct-GGUF)
CHECK_INTERVAL = 60               # раз в сколько секунд проверять экран (300 = 5 мин)
MOTION_SAMPLE_SECONDS = 3          # сколько секунд сравнивать кадры на движение
RECHECK_FALSE_INTERVAL = 900       # раз в сколько секунд перепроверять статичный кадр после False (900 = 15 мин)
MAX_CLICK_ATTEMPTS = 2             # сколько раз пробовать кликнуть, если экран остался замершим
AUTO_UNLOAD = True                 # True = сразу выгружать модель в 0 МБ после проверки
SAVE_DEBUG_SCREENSHOTS = True      # True = сохранять скриншоты с точкой клика в папку debug_clicks
MAX_DEBUG_FILES = 30               # сколько последних скриншотов хранить в debug_clicks
# -----------------

BASE_HOST = "http://localhost:1235"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEBUG_DIR = os.path.join(SCRIPT_DIR, "debug_clicks")

# Корректные координаты клика при двух мониторах и масштабировании Windows
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

client = OpenAI(base_url=f"{BASE_HOST}/v1", api_key="lm-studio")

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
            print(f"[LM Studio] Модель '{inst_id}' выгружена из памяти.")
        except Exception as e:
            print(f"[LM Studio] Не удалось выгрузить '{inst_id}':", e)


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


def cleanup_debug_screenshots() -> None:
    if MAX_DEBUG_FILES <= 0 or not os.path.isdir(DEBUG_DIR):
        return
    files = sorted(
        f for f in os.listdir(DEBUG_DIR)
        if f.startswith("click_") and f.endswith(".jpg")
    )
    for old_file in files[:-MAX_DEBUG_FILES]:
        try:
            os.remove(os.path.join(DEBUG_DIR, old_file))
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


def ask_ai(model_id: str, img: Image.Image, temperature: float = 0.0) -> dict:
    b64 = encode_image(img)
    response = client.chat.completions.create(
        model=model_id,
        temperature=temperature,
        extra_body={"ttl": 60},
        messages=[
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
    )
    text = response.choices[0].message.content or ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()

    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        print("Ответ модели без JSON:", text)
        return {"found": False}
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        print("Битый JSON:", text)
        return {"found": False}


def choose_monitors(sct) -> list[int]:
    physical = sct.monitors[1:]
    if len(physical) == 1:
        return [1]

    print("\nНайдены мониторы:")
    for i, m in enumerate(physical, start=1):
        role = " (основной)" if m["left"] == 0 and m["top"] == 0 else ""
        print(f"  {i}: {m['width']}x{m['height']}{role}")

    choice = input("За каким следить? Введи номер (1, 2) или просто нажми Enter для всех: ").strip()
    if choice.isdigit() and 1 <= int(choice) <= len(physical):
        return [int(choice)]
    return list(range(1, len(physical) + 1))


def main():
    model_id = get_model_id()
    print(f"Подключено к LM Studio. Модель: {model_id}")

    with mss.MSS() as sct:
        target_monitors = choose_monitors(sct)
        print(
            f"Наблюдение запущено (мониторы: {target_monitors}, проверка раз в {CHECK_INTERVAL} сек, "
            f"перепроверка статики раз в {RECHECK_FALSE_INTERVAL} сек, "
            f"мгновенная выгрузка: {'вкл' if AUTO_UNLOAD else 'выкл'}). Выход: Ctrl+C.\n"
        )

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
                            print(f"[Монитор {idx}] Экран замер — проверяю через ИИ{recheck_tag}{tag}...")

                            t0 = time.time()
                            last_check_time[idx] = t0
                            ai_used = True

                            result = ask_ai(model_id, current_img, temperature=temp)
                            print(f"[Монитор {idx}] Ответ за {time.time() - t0:.2f} сек:", result)

                            bbox = result.get("bbox_2d")
                            if result.get("found") and isinstance(bbox, list) and len(bbox) == 4:
                                try:
                                    coords = [float(v) for v in bbox]
                                except (TypeError, ValueError):
                                    print(f"[Монитор {idx}] Некорректный формат координат, не кликаю: {bbox}")
                                    if attempt < MAX_CLICK_ATTEMPTS:
                                        continue
                                    last_false_sig[idx] = current_sig
                                    break

                                if not all(0 <= v <= 1000 for v in coords):
                                    print(f"[Монитор {idx}] Странные координаты вне 0..1000, не кликаю: {coords}")
                                    if attempt < MAX_CLICK_ATTEMPTS:
                                        continue
                                    last_false_sig[idx] = current_sig
                                    break

                                x1, y1, x2, y2 = coords
                                cx = (x1 + x2) / 2.0
                                cy = (y1 + y2) / 2.0

                                if SAVE_DEBUG_SCREENSHOTS:
                                    saved = save_debug_screenshot(current_img, coords, result.get("answer"))
                                    print(f"[Монитор {idx}] Скриншот клика сохранён: {saved}")

                                click_x = int(monitor["left"] + (cx / 1000.0) * monitor["width"])
                                click_y = int(monitor["top"] + (cy / 1000.0) * monitor["height"])

                                old_x, old_y = pyautogui.position()
                                pyautogui.click(click_x, click_y)
                                pyautogui.moveTo(old_x, old_y)
                                print(f"[Монитор {idx}] -> Кликнул по '{result.get('answer')}' в ({click_x}, {click_y})")
                                last_false_sig[idx] = None

                                # Проверяем, пошло ли видео после клика (пока модель ещё загружена)
                                if attempt < MAX_CLICK_ATTEMPTS:
                                    time.sleep(2)
                                    sig_c1 = screen_signature(grab_screen(sct, monitor))
                                    time.sleep(2)
                                    img_c2 = grab_screen(sct, monitor)
                                    sig_c2 = screen_signature(img_c2)
                                    if float(np.mean(np.abs(sig_c2 - sig_c1))) >= 1.0:
                                        print(f"[Монитор {idx}] Видео пошло дальше.")
                                        break
                                    print(f"[Монитор {idx}] После клика экран всё ещё замер — пробую ещё раз...")
                                    current_img = img_c2
                                    current_sig = sig_c2
                            else:
                                last_false_sig[idx] = current_sig
                                break
                    else:
                        last_false_sig[idx] = None

            except Exception as e:
                print(f"[Ошибка цикла] {e}. Продолжаю работу через {CHECK_INTERVAL} сек...")
            finally:
                if AUTO_UNLOAD and ai_used:
                    unload_model(model_id)

            time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nБот остановлен.")