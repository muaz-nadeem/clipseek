import numpy as np
import pytest

pytest.importorskip("cv2")

from app.ml.motion import MotionGate
from app.services.query_parser import parse_query, parse_time


def _scene():
    rng = np.random.default_rng(1)
    return rng.integers(60, 120, (180, 320, 3), dtype=np.uint8)


def test_static_scene_is_idle_and_moving_object_is_active():
    gate = MotionGate()
    base = _scene()
    assert gate.update(base).active  # first frame is always "new"
    for _ in range(20):
        assert not gate.update(base.copy()).active
    moving = base.copy()
    moving[60:140, 100:140] = 255  # a person-sized bright blob
    assert gate.update(moving).active


def test_tiny_clock_changes_are_ignored():
    gate = MotionGate()
    base = _scene()
    gate.update(base)
    for i in range(40):
        frame = base.copy()
        # Burned-in clock digits: a few pixels flipping every frame in a corner.
        frame[5:9, 5:12] = 255 if i % 2 else 0
        assert not gate.update(frame).active


def test_global_lighting_change_is_flagged():
    gate = MotionGate()
    base = _scene()
    for _ in range(10):
        gate.update(base)
    result = gate.update(np.clip(base.astype(int) + 100, 0, 255).astype(np.uint8))
    assert result.global_change


@pytest.mark.parametrize("text,seconds", [("1:30", 90), ("01:02:03", 3723), ("2 min", 120), ("1m30s", 90), ("45 seconds", 45)])
def test_parse_time(text, seconds):
    assert parse_time(text) == seconds


def test_question_becomes_visual_description_with_filters():
    parsed = parse_query("Did a white car park here after 2:00?")
    assert parsed.intent == "yesno"
    assert parsed.visual == "a white car park here"
    assert parsed.start == 120 and parsed.end is None
    assert "car" in parsed.class_names and "truck" in parsed.class_names
    assert parsed.colors == ["white"]


def test_count_and_when_intents():
    count = parse_query("How many people walked by between 1:00 and 3 min?")
    assert count.intent == "count" and count.visual == "person walked by"
    assert (count.start, count.end) == (60, 180)
    when = parse_query("when did someone carrying a backpack appear?")
    assert when.intent == "when" and "person" in when.class_names


def test_last_minutes_resolves_against_duration():
    parsed = parse_query("any movement in the last 5 minutes?")
    assert parsed.resolve_range(600) == (300, None)
    assert parsed.visual == "a person"


def test_empty_scaffolding_falls_back():
    assert parse_query("is there?").visual == "a person"
