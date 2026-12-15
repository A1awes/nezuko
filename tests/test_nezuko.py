import json
from unittest import mock

import numpy as np
import pytest
from PIL import Image

import nezuko


def test_parse_monitor_choice():
    assert nezuko.parse_monitor_choice("", 3) == [1, 2, 3]
    assert nezuko.parse_monitor_choice("2", 3) == [2]
    assert nezuko.parse_monitor_choice("3, 1; 3", 3) == [1, 3]
    assert nezuko.parse_monitor_choice("1 99 abc", 2) == [1]
    assert nezuko.parse_monitor_choice("0 99", 2) == [1, 2]


def test_parse_ai_response_clean_and_think():
    raw = '<think>проверяю экран</think>\n{"found": true, "type": "check", "answer": "51", "bbox_2d": [100, 200, 300, 400]}'
    assert nezuko.parse_ai_response(raw) == {
        "found": True,
        "type": "check",
        "answer": "51",
        "bbox_2d": [100, 200, 300, 400],
    }


def test_parse_ai_response_invalid():
    assert nezuko.parse_ai_response("ничего не найдено") == {"found": False}
    assert nezuko.parse_ai_response("{broken json") == {"found": False}


def test_parse_bbox_and_click_coords():
    coords = nezuko.parse_bbox([300, 400, 500, 600])
    assert coords == [300.0, 400.0, 500.0, 600.0]

    # Второй монитор слева от основного (отрицательный left)
    monitor = {"left": -1920, "top": 0, "width": 1920, "height": 1080}
    assert nezuko.bbox_to_click(coords, monitor) == (-1152, 540)

    assert nezuko.parse_bbox([0, 0, 1280, 720]) is None
    assert nezuko.parse_bbox([-5, 10, 20, 30]) is None
    assert nezuko.parse_bbox(["x", 0, 10, 10]) is None
    assert nezuko.parse_bbox([1, 2, 3]) is None


def test_resolve_button_bbox_check_continue_and_player_error():
    # Проверка с числами: модель обвела ВЕСЬ ряд из 4 кнопок (≈7.3 в пикселях)
    # -> Python сам берёт четверть ряда по индексу answer ('79' — кнопка 1)
    res_row = {
        "found": True,
        "type": "check",
        "answer": " 79 ",
        "options": ['"79"', "71", "97", "39"],
        "bbox_2d": [324, 560, 604, 628],
    }
    fixed, was_split = nezuko.resolve_button_bbox(res_row, [324.0, 560.0, 604.0, 628.0])
    assert was_split is True
    assert fixed == [324.0, 560.0, 394.0, 628.0]

    # Числа НЕТ в options -> None (защита от галлюцинаций 4B)
    res_hallucinated = {
        "found": True,
        "type": "check",
        "answer": "99",
        "options": ["11", "22", "33", "44"],
        "bbox_2d": [324, 560, 604, 628],
    }
    assert nezuko.resolve_button_bbox(res_hallucinated, [324.0, 560.0, 604.0, 628.0]) == (None, False)

    # Узкая рамка ОДНОЙ кнопки больше не принимается (даже если число есть в options):
    # координаты кнопки выбирает программа, а не модель
    res_narrow = {
        "found": True,
        "type": "check",
        "answer": "45",
        "options": ["41", "25", "54", "45"],
        "bbox_2d": [560, 517, 638, 590],
    }
    assert nezuko.resolve_button_bbox(res_narrow, [560.0, 517.0, 638.0, 590.0]) == (None, False)

    # Проверка без чисел ("Продолжить просмотр"): широкая кнопка НЕ должна резаться или блокироваться
    res_cont = {
        "found": True,
        "type": "continue",
        "answer": "Продолжить просмотр",
        "bbox_2d": [460, 560, 790, 660],
    }
    same_c, split_c = nezuko.resolve_button_bbox(res_cont, [460.0, 560.0, 790.0, 660.0])
    assert split_c is False
    assert same_c == [460.0, 560.0, 790.0, 660.0]

    # Даже если модель ошибочно поставила type="check" на текстовую кнопку "Продолжить просмотр" — пропускаем
    res_cont_mis = {
        "found": True,
        "type": "check",
        "answer": "Продолжить просмотр",
        "bbox_2d": [460, 560, 790, 660],
    }
    assert nezuko.resolve_button_bbox(res_cont_mis, [460.0, 560.0, 790.0, 660.0]) == (
        [460.0, 560.0, 790.0, 660.0],
        False,
    )

    # Ошибка плеера: широкая кнопка "Переподключиться" НЕ должна разрезаться
    res_err = {
        "found": True,
        "type": "player_error",
        "answer": "Переподключиться",
        "options": ["Переподключиться", "Выйти из полноэкранного режима"],
        "bbox_2d": [350, 520, 650, 580],
    }
    same, err_split = nezuko.resolve_button_bbox(res_err, [350.0, 520.0, 650.0, 580.0])
    assert err_split is False
    assert same == [350.0, 520.0, 650.0, 580.0]


def test_resolve_button_bbox_real_captcha_geometry():
    """Реальные случаи из лога 15.12.2026 (монитор 1920×1080)."""
    res = {"type": "check", "answer": "51", "options": ["81", "54", "15", "51"]}

    # Рамка всего ряда (≈7.3 в пикселях) -> Python сам берёт 4-ю кнопку
    fixed, split = nezuko.resolve_button_bbox(res, [379.7, 488.0, 668.2, 558.3], 16 / 9)
    assert split is True
    assert fixed == pytest.approx([596.1, 488.0, 668.2, 558.3], abs=0.2)

    # Ошибочная рамка из лога 02:55:52 (часть ряда) -> отказ
    assert nezuko.resolve_button_bbox(res, [379.0, 496.0, 600.0, 558.0], 16 / 9) == (None, False)

    # Ошибочная рамка из лога 02:56:05 (одна кнопка) -> отказ
    res2 = {"type": "check", "answer": "51", "options": ["21", "51", "58", "15"]}
    assert nezuko.resolve_button_bbox(res2, [340.0, 567.0, 409.0, 626.0], 16 / 9) == (None, False)


def test_resolve_button_bbox_rejects_bad_options():
    row = [379.7, 488.0, 668.2, 558.3]
    base = {"type": "check", "answer": "51"}
    # не 4 кнопки
    assert nezuko.resolve_button_bbox({**base, "options": ["51", "15", "21"]}, row) == (None, False)
    # дубликат ответа в options
    assert nezuko.resolve_button_bbox({**base, "options": ["51", "51", "15", "21"]}, row) == (None, False)
    # ответа нет среди options
    assert nezuko.resolve_button_bbox({**base, "options": ["11", "22", "33", "44"]}, row) == (None, False)
    # continue не трогаем
    cont = {"type": "continue", "answer": "Продолжить просмотр"}
    assert nezuko.resolve_button_bbox(cont, [100.0, 100.0, 200.0, 150.0]) == (
        [100.0, 100.0, 200.0, 150.0],
        False,
    )


def test_crop_center_zoom_and_remap():
    img = Image.new("RGB", (1920, 1080))
    crop, box = nezuko.crop_center_zoom(img, 0.5)
    assert crop.size == (1280, 720)
    assert box == (0.25, 0.25, 0.5, 0.5)
    assert nezuko.remap_bbox_from_crop([0, 0, 1000, 1000], box) == [250.0, 250.0, 750.0, 750.0]
    assert nezuko.remap_bbox_from_crop("мусор", box) == "мусор"


def test_screens_similar_blocks():
    base = np.full((90, 160), 20, dtype=np.int16)
    assert nezuko.screens_similar(base, base.copy()) is True

    # 1 маленький угловой блок изменился (например, часы) -> кадр всё ещё считается тем же
    clock_only = base.copy()
    clock_only[0:10, 145:160] = 60
    assert nezuko.screens_similar(base, clock_only) is True

    # Тёмное всплывающее окно в центре (перекрывает >= 2 блока, но среднее по всему экрану < 1.5) -> кэш сбрасывается!
    dark_modal = base.copy()
    dark_modal[25:65, 50:110] = 28
    assert float(np.mean(np.abs(dark_modal - base))) < 1.5
    assert nezuko.screens_similar(base, dark_modal) is False


def test_is_forbidden_answer():
    assert nezuko.is_forbidden_answer("Хватит на сегодня") is True
    assert nezuko.is_forbidden_answer("  хватит на сегодня ") is True
    assert nezuko.is_forbidden_answer("Продолжить просмотр") is False
    assert nezuko.is_forbidden_answer("51") is False


def test_build_prompt_modes_and_post_reload():
    p_check = nezuko.build_prompt(recover_player_errors=False)
    assert "player_error" not in p_check
    assert '"type": "continue"' in p_check
    assert "Продолжить просмотр" in p_check

    p_full = nezuko.build_prompt(recover_player_errors=True)
    assert "player_error" in p_full
    assert '"type": "continue"' in p_full
    assert '"loading": true' in p_full
    assert "замершим кадром серии" in p_full

    p_retry = nezuko.build_prompt(
        recover_player_errors=True,
        failed_buttons=["Повторить", "Выйти из полноэкранного режима"],
    )
    assert '"Повторить"' in p_retry
    assert '"Выйти из полноэкранного режима"' in p_retry
    assert '"loading": true' in p_retry

    # Проверяем приоритеты post-reload промпта
    assert "click_resume" in nezuko.PROMPT_POST_RELOAD
    assert "click_play" in nezuko.PROMPT_POST_RELOAD
    assert "Продолжить с" in nezuko.PROMPT_POST_RELOAD
    assert "not_found" in nezuko.PROMPT_POST_RELOAD
    assert "abort" in nezuko.PROMPT_POST_RELOAD

    # Проверяем промпт возврата в полноэкранный режим
    assert "click_fullscreen" in nezuko.PROMPT_FULLSCREEN
    assert "already_fullscreen" in nezuko.PROMPT_FULLSCREEN
    assert "not_found" in nezuko.PROMPT_FULLSCREEN


def test_check_prompts_require_full_row_bbox():
    # Контракт 1.2.7: для числовой проверки модель возвращает рамку ВСЕГО ряда из 4 кнопок
    for prompt in (nezuko.PROMPT_CHECK, nezuko.PROMPT_FULL):
        assert "ВСЕГО РЯДА" in prompt
        assert "КООРДИНАТЫ ВЫБИРАЕТ ПРОГРАММА" in prompt
        assert "ТОЛЬКО ОДНОЙ совпавшей кнопки" not in prompt
    # Для continue / player_error по-прежнему нужна рамка одной кнопки
    assert "bbox_2d ТОЛЬКО этой кнопки" in nezuko.PROMPT_FULL


def test_version_is_127():
    assert nezuko.__version__ == "1.2.7"


def test_parse_ai_response_loading():
    raw = '{"found": false, "loading": true}'
    parsed = nezuko.parse_ai_response(raw)
    assert parsed == {"found": False, "loading": True}


def test_file_logger_writes_plain_text(tmp_path):
    log_file = tmp_path / "nezuko.log"
    nezuko.setup_file_logger(True, str(log_file))
    try:
        nezuko.log("Тестовое событие", kind="ok", monitor=1)
    finally:
        nezuko.setup_file_logger(False)

    content = log_file.read_text(encoding="utf-8")
    assert "[M1]" in content
    assert "Тестовое событие" in content
    assert "\x1b[" not in content


def test_cleanup_debug_screenshots(tmp_path):
    for i in range(5):
        (tmp_path / f"click_2026-12-12_00-00-0{i}_ans-51.jpg").write_bytes(b"img")
    (tmp_path / "other.jpg").write_bytes(b"keep")

    nezuko.cleanup_debug_screenshots(debug_dir=str(tmp_path), max_files=2)

    remaining = sorted(p.name for p in tmp_path.iterdir())
    assert remaining == [
        "click_2026-12-12_00-00-03_ans-51.jpg",
        "click_2026-12-12_00-00-04_ans-51.jpg",
        "other.jpg",
    ]


def test_load_config_creates_default(tmp_path):
    cfg_file = tmp_path / "config.json"
    cfg = nezuko.load_config(str(cfg_file))

    assert cfg_file.exists()
    assert cfg == nezuko.DEFAULT_CONFIG
    assert json.loads(cfg_file.read_text(encoding="utf-8")) == nezuko.DEFAULT_CONFIG


def test_load_config_merges_and_validates(tmp_path):
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(
        json.dumps(
            {
                "base_host": "http://localhost:1234/",
                "check_interval": 300,
                "auto_unload": False,
                "recover_player_errors": False,
                "stuck_reload_cycles": 0,
                "auto_fullscreen_after_reload": False,
                "fast_recheck_seconds": 2,
                "keep_screen_awake": False,
                "restore_window_focus": False,
                "save_log_file": False,
                "max_debug_files": -5,
                "model_id": "",
            }
        ),
        encoding="utf-8",
    )

    cfg = nezuko.load_config(str(cfg_file))
    assert cfg["base_host"] == "http://localhost:1234"
    assert cfg["check_interval"] == 300
    assert cfg["auto_unload"] is False
    assert cfg["recover_player_errors"] is False
    assert cfg["stuck_reload_cycles"] == 0
    assert cfg["auto_fullscreen_after_reload"] is False
    assert cfg["fast_recheck_seconds"] == 5
    assert cfg["keep_screen_awake"] is False
    assert cfg["restore_window_focus"] is False
    assert cfg["save_log_file"] is False
    assert cfg["max_debug_files"] == 0
    assert cfg["model_id"] == nezuko.DEFAULT_CONFIG["model_id"]
    assert cfg["recheck_false_interval"] == 900


def test_load_config_invalid_json_preserves_file(tmp_path):
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text("{broken json", encoding="utf-8")

    cfg = nezuko.load_config(str(cfg_file))
    assert cfg == nezuko.DEFAULT_CONFIG
    assert cfg_file.read_text(encoding="utf-8") == "{broken json"


def test_parse_action_en_and_ru():
    assert nezuko.parse_action("r") == "restart"
    assert nezuko.parse_action("К") == "restart"
    assert nezuko.parse_action("1") == "restart"
    assert nezuko.parse_action("s") == "settings"
    assert nezuko.parse_action("Ы") == "settings"
    assert nezuko.parse_action("н") == "settings"
    assert nezuko.parse_action("2") == "settings"
    assert nezuko.parse_action("p") == "presets"
    assert nezuko.parse_action("З") == "presets"
    assert nezuko.parse_action("3") == "presets"
    assert nezuko.parse_action("b") == "welcome"
    assert nezuko.parse_action("") == "exit"
    assert nezuko.parse_action("q") == "exit"


def test_parse_welcome_action():
    assert nezuko.parse_welcome_action("") == "start"
    assert nezuko.parse_welcome_action("s") == "settings"
    assert nezuko.parse_welcome_action("Ы") == "settings"
    assert nezuko.parse_welcome_action("p") == "presets"
    assert nezuko.parse_welcome_action("З") == "presets"
    assert nezuko.parse_welcome_action("r") == "refresh"
    assert nezuko.parse_welcome_action("q") == "exit"
    assert nezuko.parse_welcome_action("Й") == "exit"
    assert nezuko.parse_welcome_action("xyz") == "invalid"


def test_parse_setting_input_and_presets(tmp_path):
    assert nezuko.parse_setting_input("check_interval", "120") == (True, 120)
    assert nezuko.parse_setting_input("check_interval", "0")[0] is False
    assert nezuko.parse_setting_input("check_interval", "abc")[0] is False
    assert nezuko.parse_setting_input("max_debug_files", "0") == (True, 0)
    assert nezuko.parse_setting_input("stuck_reload_cycles", "0") == (True, 0)
    assert nezuko.parse_setting_input("auto_fullscreen_after_reload", "да") == (True, True)
    assert nezuko.parse_setting_input("fast_recheck_seconds", "3")[0] is False
    assert nezuko.parse_setting_input("fast_recheck_seconds", "20") == (True, 20)
    assert nezuko.parse_setting_input("auto_unload", "нет") == (True, False)
    assert nezuko.parse_setting_input("recover_player_errors", "выкл") == (True, False)
    assert nezuko.parse_setting_input("keep_screen_awake", "нет") == (True, False)
    assert nezuko.parse_setting_input("restore_window_focus", "выкл") == (True, False)
    assert nezuko.parse_setting_input("save_log_file", "да") == (True, True)
    assert nezuko.parse_setting_input("base_host", "http://127.0.0.1:1234/") == (
        True,
        "http://127.0.0.1:1234",
    )
    assert nezuko.parse_setting_input("base_host", "localhost:1234")[0] is False

    assert nezuko.detect_preset_name(nezuko.DEFAULT_CONFIG) == "Обычный"
    updated, name = nezuko.apply_preset(nezuko.DEFAULT_CONFIG, "2")
    assert name == "Ночной / кино"
    assert nezuko.detect_preset_name(updated) == "Ночной / кино"
    assert updated["check_interval"] == 300
    assert updated["auto_unload"] is True

    custom = updated.copy()
    custom["check_interval"] = 180
    assert nezuko.detect_preset_name(custom) == "Свой"

    same, none_name = nezuko.apply_preset(nezuko.DEFAULT_CONFIG, "99")
    assert none_name is None
    assert same == nezuko.DEFAULT_CONFIG

    cfg_file = tmp_path / "config.json"
    assert nezuko.save_config(updated, str(cfg_file)) is True
    assert nezuko.load_config(str(cfg_file))["check_interval"] == 300


def test_format_monitors_summary():
    assert nezuko.format_monitors_summary([]) == "не определены"
    assert nezuko.format_monitors_summary([{"width": 1920, "height": 1080}]) == "1 шт. (1920×1080)"
    multi = nezuko.format_monitors_summary(
        [{"width": 2560, "height": 1440}, {"width": 1920, "height": 1080}]
    )
    assert multi == "2 шт. (2560×1440, 1920×1080) · выбор после Enter"


def test_sleep_interruptible_zero():
    nezuko._sleep_interruptible(0)
    nezuko._sleep_interruptible(0.01)


def test_set_keep_awake_safe():
    # На Linux/macOS no-op, на Windows вызывает WinAPI без исключений
    nezuko.set_keep_awake(True)
    nezuko.set_keep_awake(False)


def test_recover_after_reload_two_stage_scroll_and_resume():
    """Проверяет двухэтапный поиск плеера после F5:
    даже если страница менялась при отрисовке после F5, бот НЕ считает это
    автозапуском видео, а вызывает ИИ, скроллит вниз -> вверх и кликает 'Продолжить с ...'."""

    scrolls = []
    clicks = []
    f5_pressed = []

    frame_rendering = Image.new("RGB", (320, 180), color=(5, 5, 10))
    frame_static = Image.new("RGB", (320, 180), color=(15, 15, 25))
    frame_after_down = Image.new("RGB", (320, 180), color=(35, 35, 50))
    frame_player_up = Image.new("RGB", (320, 180), color=(60, 40, 90))
    frame_moving = Image.new("RGB", (320, 180), color=(120, 180, 140))

    # Последовательность возвращаемых кадров при grab_screen:
    # 1-3: _wait_page_settled (сначала отрисовка изменила кадр, потом стабилизировался!)
    # 4-5: scroll down step 1 (before/after -> сдвинулся)
    # 6-7: scroll down step 2 (before/after -> упёрлись в низ, кадр не изменился!)
    # 8-9: scroll up step 1 (before/after -> сдвинулся, появился плеер!)
    # 10-11: _check_video_moving после клика по "Продолжить с 44:31" (движется!)
    # 12: скриншот панели управления для enter_fullscreen
    frames = iter([
        frame_rendering, frame_static, frame_static,
        frame_static, frame_after_down,
        frame_after_down, frame_after_down,
        frame_after_down, frame_player_up,
        frame_player_up, frame_moving,
        frame_moving,
    ])

    ai_responses = iter([
        {"action": "not_found"},  # шаг 0 (текущий экран)
        {"action": "not_found"},  # этап 1: вниз 1/2 (шаг 2/2 пропустится, т.к. упёрлись в низ)
        {
            "action": "click_resume",
            "answer": "Продолжить с 44:31 · 1 эп.",
            "bbox_2d": [410, 580, 610, 630],
        },  # этап 2: вверх 1/4 -> найден плеер с кнопкой "Продолжить с..."
    ])

    monitor = {"left": 0, "top": 0, "width": 1920, "height": 1080}

    with (
        mock.patch.object(nezuko, "_sleep_interruptible", lambda _: None),
        mock.patch.object(nezuko, "grab_screen", lambda sct, mon: next(frames)),
        mock.patch.object(nezuko, "ask_ai_post_reload", lambda *a, **kw: next(ai_responses)),
        mock.patch.object(
            nezuko,
            "ask_ai_fullscreen",
            lambda *a, **kw: {"action": "click_fullscreen", "bbox_2d": [920, 880, 960, 930]},
        ),
        mock.patch.object(nezuko.pyautogui, "position", lambda: (10, 10), create=True),
        mock.patch.object(nezuko.pyautogui, "moveTo", lambda x, y: None, create=True),
        mock.patch.object(nezuko.pyautogui, "click", lambda x, y: clicks.append((x, y)), create=True),
        mock.patch.object(nezuko.pyautogui, "press", lambda k: f5_pressed.append(k), create=True),
        mock.patch.object(nezuko.pyautogui, "scroll", lambda n: scrolls.append(n), create=True),
    ):
        ok = nezuko.recover_after_reload(
            sct=object(),
            monitor=monitor,
            idx=1,
            client=object(),
            model_id="qwen3-vl-4b-instruct",
            auto_unload=True,
            save_debug=False,
            max_debug_files=0,
        )

    assert ok is True
    # После клика по "Продолжить с 44:31" плеер в фокусе -> сразу разворачивается клавишей F
    assert f5_pressed == ["f5", "f"]
    # Были попытки скролла вниз (-600, -600 -> низ), затем наверх (+700)
    assert scrolls == [-600, -600, 700]
    # 1-й клик — фокус перед F5, 2-й — "Продолжить с 44:31" (без рискованного клика по PiP/чату)
    assert len(clicks) == 2
    assert clicks[1] == (int(0.51 * 1920), int(0.605 * 1080))


def test_enter_fullscreen_hotkey_fallback_and_already_fullscreen():
    """Проверяет фолбэк клавишей F при ненайденной кнопке ⛶ и пропуск, если уже в полном экране."""
    frame = Image.new("RGB", (320, 180), color=(30, 30, 40))
    monitor = {"left": 0, "top": 0, "width": 1920, "height": 1080}

    pressed = []
    clicks = []
    with (
        mock.patch.object(nezuko, "_sleep_interruptible", lambda _: None),
        mock.patch.object(nezuko, "grab_screen", lambda sct, mon: frame),
        mock.patch.object(nezuko, "ask_ai_fullscreen", lambda *a, **kw: {"action": "not_found"}),
        mock.patch.object(nezuko.pyautogui, "position", lambda: (50, 50), create=True),
        mock.patch.object(nezuko.pyautogui, "moveTo", lambda x, y: None, create=True),
        mock.patch.object(nezuko.pyautogui, "click", lambda x, y: clicks.append((x, y)), create=True),
        mock.patch.object(nezuko.pyautogui, "press", lambda k: pressed.append(k), create=True),
    ):
        ok = nezuko.enter_fullscreen(
            sct=object(),
            monitor=monitor,
            idx=1,
            client=object(),
            model_id="qwen3-vl-4b-instruct",
            auto_unload=True,
            save_debug=False,
            max_debug_files=0,
            player_point=(960, 540),
            allow_hotkey_fallback=True,
        )
    assert ok is True
    assert clicks == []
    assert pressed == ["f"]

    # При автозапуске без клика (allow_hotkey_fallback=False) и already_fullscreen — не кликает и не жмёт F
    pressed.clear()
    with (
        mock.patch.object(nezuko, "_sleep_interruptible", lambda _: None),
        mock.patch.object(nezuko, "grab_screen", lambda sct, mon: frame),
        mock.patch.object(nezuko, "ask_ai_fullscreen", lambda *a, **kw: {"action": "already_fullscreen"}),
        mock.patch.object(nezuko.pyautogui, "position", lambda: (50, 50), create=True),
        mock.patch.object(nezuko.pyautogui, "moveTo", lambda x, y: None, create=True),
        mock.patch.object(nezuko.pyautogui, "click", lambda x, y: clicks.append((x, y)), create=True),
        mock.patch.object(nezuko.pyautogui, "press", lambda k: pressed.append(k), create=True),
    ):
        ok_fs = nezuko.enter_fullscreen(
            sct=object(),
            monitor=monitor,
            idx=1,
            client=object(),
            model_id="qwen3-vl-4b-instruct",
            auto_unload=True,
            save_debug=False,
            max_debug_files=0,
            player_point=(960, 540),
            allow_hotkey_fallback=False,
        )
    assert ok_fs is True
    assert clicks == []
    assert pressed == []


def test_recover_after_reload_waits_when_player_loading():
    """Если после F5 плеер уже в кадре, но ещё прогружается (action='loading'),
    бот ждёт на месте без скролла и кликает Play, когда кнопка появляется."""
    scrolls = []
    clicks = []

    frame_loading = Image.new("RGB", (320, 180), color=(20, 20, 30))
    frame_ready = Image.new("RGB", (320, 180), color=(50, 40, 80))
    frame_moving = Image.new("RGB", (320, 180), color=(140, 180, 120))

    # 1-2: _wait_page_settled (стабильный кадр загрузки)
    # 3: кадр после 4 сек ожидания (появилась кнопка Play)
    # 4-5: _check_video_moving после клика Play (видео пошло!)
    # 6: кадр для enter_fullscreen
    frames = iter([
        frame_loading, frame_loading,
        frame_ready,
        frame_ready, frame_moving,
        frame_moving,
    ])
    ai_responses = iter([
        {"action": "loading"},
        {"action": "click_play", "answer": "Play", "bbox_2d": [460, 300, 540, 420]},
    ])
    monitor = {"left": 0, "top": 0, "width": 1920, "height": 1080}

    with (
        mock.patch.object(nezuko, "_sleep_interruptible", lambda _: None),
        mock.patch.object(nezuko, "grab_screen", lambda sct, mon: next(frames)),
        mock.patch.object(nezuko, "ask_ai_post_reload", lambda *a, **kw: next(ai_responses)),
        mock.patch.object(
            nezuko,
            "ask_ai_fullscreen",
            lambda *a, **kw: {"action": "already_fullscreen"},
        ),
        mock.patch.object(nezuko.pyautogui, "position", lambda: (10, 10), create=True),
        mock.patch.object(nezuko.pyautogui, "moveTo", lambda x, y: None, create=True),
        mock.patch.object(nezuko.pyautogui, "click", lambda x, y: clicks.append((x, y)), create=True),
        mock.patch.object(nezuko.pyautogui, "press", lambda k: None, create=True),
        mock.patch.object(nezuko.pyautogui, "scroll", lambda n: scrolls.append(n), create=True),
    ):
        ok = nezuko.recover_after_reload(
            sct=object(),
            monitor=monitor,
            idx=1,
            client=object(),
            model_id="qwen3-vl-4b-instruct",
            auto_unload=True,
            save_debug=False,
            max_debug_files=0,
        )

    assert ok is True
    assert scrolls == []
    assert len(clicks) == 2


def test_detect_spinner_motion():
    base = np.full((90, 160), 100, dtype=np.int16)
    # Статичный кадр -> False
    assert nezuko.detect_spinner_motion(base, base.copy()) is False

    # Компактный спиннер в области плеера (левый-центр, как в оконном режиме) -> True
    with_spinner = base.copy()
    with_spinner[40:48, 55:63] = 140
    assert float(np.mean(np.abs(with_spinner - base))) < 1.0
    assert nezuko.detect_spinner_motion(base, with_spinner) is True

    # Часы в правом нижнем углу -> False (вне зоны плеера)
    with_clock = base.copy()
    with_clock[82:88, 145:158] = 160
    assert nezuko.detect_spinner_motion(base, with_clock) is False

    # Слишком широкое изменение по всему экрану -> False
    wide_change = base.copy()
    wide_change[30:35, 30:110] = 130
    assert nezuko.detect_spinner_motion(base, wide_change) is False


def test_prompts_forbid_episode_bar_and_handle_offline():
    p_check = nezuko.build_prompt(recover_player_errors=False)
    assert "номеров серий" in p_check

    p_full = nezuko.build_prompt(recover_player_errors=True)
    assert "номеров серий" in p_full
    assert '"offline": true' in p_full


def test_is_sequential_options_blocks_episode_bar():
    # Панель номеров серий (даже если answer попал в список!) — всегда блокируется
    assert nezuko.is_sequential_options(["187", "188", "189", "190"]) is True
    assert nezuko.is_sequential_options(["1", "2", "3"]) is True
    assert nezuko.is_sequential_options(["19", "14", "41", "34"]) is False
    assert nezuko.is_sequential_options(["10", "11"]) is False

    res_episode_hit = {
        "found": True,
        "type": "check",
        "answer": "189",
        "options": ["187", "188", "189", "190"],
        "bbox_2d": [450, 900, 480, 935],
    }
    assert nezuko.resolve_button_bbox(res_episode_hit, [450.0, 900.0, 480.0, 935.0]) == (None, False)


def test_should_keep_model_warm():
    assert nezuko.should_keep_model_warm({1: 0, 2: 0}, {1: 0, 2: 0}) is False
    assert nezuko.should_keep_model_warm({1: 1, 2: 0}, {1: 0, 2: 0}) is True
    assert nezuko.should_keep_model_warm({1: 0, 2: 0}, {1: 0, 2: 2}) is True


def test_foreground_window_helpers_safe():
    # На Linux/macOS no-op, на Windows безопасно читает/восстанавливает HWND
    hwnd = nezuko.get_foreground_window()
    nezuko.restore_foreground_window(hwnd)
    nezuko.restore_foreground_window(None)


def test_detect_spinner_in_frames_rgb_three_phases():
    # Имитируем яркий кадр 480×270 RGB с тонким фиолетовым кольцом спиннера,
    # которое крутится в одной точке (x=180..198, y=120..138) на 3 кадрах
    base = np.full((270, 480, 3), 180, dtype=np.int16)
    f1 = base.copy()
    f2 = base.copy()
    f3 = base.copy()

    # Разные фазы вращения тонкого фиолетового кольца (R=130, G=100, B=240)
    f1[122:130, 182:186] = [130, 100, 240]
    f2[122:126, 186:194] = [130, 100, 240]
    f3[126:134, 190:194] = [130, 100, 240]

    assert nezuko.detect_spinner_in_frames(f1, f2, f3) is True
    # Обычная пауза -> False
    assert nezuko.detect_spinner_in_frames(base, base.copy(), base.copy()) is False
    # Одиночное мигание только на 1-м интервале -> False
    assert nezuko.detect_spinner_in_frames(f1, f2, f2.copy()) is False


def test_enter_fullscreen_rejects_center_screen_and_checks_prompt():
    assert "САМАЯ ПРАВАЯ" in nezuko.PROMPT_FULLSCREEN
    assert "Картинка в картинке" in nezuko.PROMPT_FULLSCREEN

    frame = Image.new("RGB", (320, 180), color=(30, 30, 40))
    monitor = {"left": 0, "top": 0, "width": 1920, "height": 1080}
    clicks = []
    pressed = []

    assert "виджет чата" in nezuko.PROMPT_FULLSCREEN

    # В vision-режиме (allow_hotkey_fallback=False) модель вернула центр экрана (cy=450 < 550) -> клик отклонён
    with (
        mock.patch.object(nezuko, "_sleep_interruptible", lambda _: None),
        mock.patch.object(nezuko, "grab_screen", lambda sct, mon: frame),
        mock.patch.object(
            nezuko,
            "ask_ai_fullscreen",
            lambda *a, **kw: {"action": "click_fullscreen", "bbox_2d": [460, 420, 520, 480]},
        ),
        mock.patch.object(nezuko.pyautogui, "position", lambda: (50, 50), create=True),
        mock.patch.object(nezuko.pyautogui, "moveTo", lambda x, y: None, create=True),
        mock.patch.object(nezuko.pyautogui, "click", lambda x, y: clicks.append((x, y)), create=True),
        mock.patch.object(nezuko.pyautogui, "press", lambda k: pressed.append(k), create=True),
    ):
        ok = nezuko.enter_fullscreen(
            sct=object(),
            monitor=monitor,
            idx=1,
            client=object(),
            model_id="qwen3-vl-4b-instruct",
            auto_unload=True,
            save_debug=False,
            max_debug_files=0,
            player_point=(960, 540),
            allow_hotkey_fallback=False,
        )
    assert ok is False
    assert clicks == []
    assert pressed == []
