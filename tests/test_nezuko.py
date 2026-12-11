import nezuko


def test_parse_monitor_choice():
    assert nezuko.parse_monitor_choice("", 3) == [1, 2, 3]
    assert nezuko.parse_monitor_choice("2", 3) == [2]
    assert nezuko.parse_monitor_choice("3, 1; 3", 3) == [1, 3]
    assert nezuko.parse_monitor_choice("1 99 abc", 2) == [1]
    assert nezuko.parse_monitor_choice("0 99", 2) == [1, 2]


def test_parse_ai_response_clean_and_think():
    raw = '<think>проверяю экран</think>\n{"found": true, "answer": "51", "bbox_2d": [100, 200, 300, 400]}'
    assert nezuko.parse_ai_response(raw) == {
        "found": True,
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
