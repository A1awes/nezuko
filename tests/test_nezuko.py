import json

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
    # Проверка с числами: модель обвела весь ряд -> делим (сравнение по цифрам) и берём кнопку 1 ('79')
    res_row = {
        "found": True,
        "type": "check",
        "answer": " 79 ",
        "options": ['"79"', "71", "97", "39"],
        "bbox_2d": [324, 560, 628, 628],
    }
    fixed, was_split = nezuko.resolve_button_bbox(res_row, [324.0, 560.0, 628.0, 628.0])
    assert was_split is True
    assert fixed == [324.0, 560.0, 400.0, 628.0]

    # Проверка с числами: широкая рамка, но числа нет в options -> None (не кликать в пустоту)
    res_bad_row = {
        "found": True,
        "type": "check",
        "answer": "79",
        "options": ["11", "22", "33", "44"],
        "bbox_2d": [324, 560, 628, 628],
    }
    assert nezuko.resolve_button_bbox(res_bad_row, [324.0, 560.0, 628.0, 628.0]) == (None, False)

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


def test_is_forbidden_answer():
    assert nezuko.is_forbidden_answer("Хватит на сегодня") is True
    assert nezuko.is_forbidden_answer("  хватит на сегодня ") is True
    assert nezuko.is_forbidden_answer("Продолжить просмотр") is False
    assert nezuko.is_forbidden_answer("51") is False


def test_build_prompt_modes():
    p_check = nezuko.build_prompt(recover_player_errors=False)
    assert "player_error" not in p_check
    assert '"type": "continue"' in p_check
    assert "Продолжить просмотр" in p_check

    p_full = nezuko.build_prompt(recover_player_errors=True)
    assert "player_error" in p_full
    assert '"type": "continue"' in p_full
    assert "Продолжить просмотр" in p_full
    assert '"loading": true' in p_full
    assert "Переподключиться" in p_full

    p_retry = nezuko.build_prompt(recover_player_errors=True, failed_button="Повторить")
    assert 'предыдущий клик по кнопке "Повторить"' in p_retry
    assert '"loading": true' in p_retry


def test_parse_ai_response_loading():
    raw = '{"found": false, "loading": true}'
    parsed = nezuko.parse_ai_response(raw)
    assert parsed == {"found": False, "loading": True}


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
    assert nezuko.parse_setting_input("auto_unload", "нет") == (True, False)
    assert nezuko.parse_setting_input("recover_player_errors", "выкл") == (True, False)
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
