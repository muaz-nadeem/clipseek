"""Indexing pipeline regression tests; require the backend runtime dependencies."""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytest.importorskip("cv2")
pytest.importorskip("ultralytics")
pytest.importorskip("transformers")
pytest.importorskip("psycopg")

import numpy as np

from app.services import indexing_service as module
from app.utils.video import VideoInfo

INFO = VideoInfo(duration=10.0, fps=25.0, width=64, height=48, codec="h264", has_video=True)


@pytest.fixture
def state(monkeypatch, tmp_path):
    source = tmp_path / "sample.mp4"
    source.write_bytes(b"x")
    conn = Mock()
    monkeypatch.setattr(module, "db_session", lambda: nullcontext(conn))
    monkeypatch.setattr(module.models, "get_video", Mock(return_value=SimpleNamespace(stored_path=str(source))))
    monkeypatch.setattr(module.models, "get_video_status", Mock(return_value="processing"))
    monkeypatch.setattr(module.models, "set_video_metadata", Mock())
    monkeypatch.setattr(module.models, "delete_objects_for_video", Mock())
    status = Mock()
    progress = Mock()
    monkeypatch.setattr(module.models, "update_video_status", status)
    monkeypatch.setattr(module.models, "update_video_progress", progress)
    monkeypatch.setattr(module, "get_storage", lambda: SimpleNamespace(local_path=lambda *a: source))
    monkeypatch.setattr(module, "probe_video", Mock(return_value=INFO))
    return status, progress, source


@pytest.mark.parametrize("stage", ["probe", "pipeline"])
def test_failure_marks_video_failed_and_propagates(monkeypatch, state, stage):
    service = module.IndexingService()
    pipeline = Mock(return_value=module.IndexStats(stored=3))
    monkeypatch.setattr(service, "_run_pipeline", pipeline)
    {"probe": module.probe_video, "pipeline": pipeline}[stage].side_effect = RuntimeError("test failure")
    with pytest.raises(RuntimeError, match="test failure"):
        service.index_video(1)
    status, progress, _ = state
    assert [call.args[2] for call in status.call_args_list] == ["processing", "failed"]
    assert status.call_args.kwargs["error_message"] == "test failure"
    assert progress.call_args.args[2] == 0.0


def test_missing_file_fails_with_clear_message(monkeypatch, state):
    status, _, source = state
    source.unlink()
    with pytest.raises(RuntimeError):
        module.IndexingService().index_video(1)
    assert "missing" in status.call_args.kwargs["error_message"]


def test_success_clears_error_and_completes_progress(monkeypatch, state):
    service = module.IndexingService()
    monkeypatch.setattr(service, "_run_pipeline", Mock(return_value=module.IndexStats(stored=3, last_timestamp=9.5)))
    service.index_video(1)
    status, progress, _ = state
    assert status.call_args.args[2] == "completed"
    assert status.call_args.kwargs["error_message"] is None
    assert progress.call_args.args[2] == 1.0
    assert progress.call_args.kwargs["object_count"] == 3


def test_deleted_video_cancels_quietly(monkeypatch, state):
    service = module.IndexingService()
    monkeypatch.setattr(service, "_run_pipeline", Mock(side_effect=module.IndexingCancelled()))
    service.index_video(1)  # no exception
    status, _, _ = state
    assert [call.args[2] for call in status.call_args_list] == ["processing"]


def _pipeline_env(monkeypatch, frames, tracks):
    detector = Mock()
    detector.detect.return_value = SimpleNamespace(boxes=None, names={0: "person"})
    tracker = Mock()
    tracker.update.side_effect = lambda boxes, frame: tracks
    monkeypatch.setattr(module, "_get_detector", lambda: detector)
    monkeypatch.setattr(module, "ObjectTracker", Mock(return_value=tracker))
    monkeypatch.setattr(module, "iter_sampled_frames", lambda *args, **kwargs: iter(frames))
    monkeypatch.setattr(module, "db_session", lambda: nullcontext(Mock()))
    monkeypatch.setattr(module.models, "delete_objects_for_video", Mock())
    monkeypatch.setattr(module.models, "get_video_status", Mock(return_value="processing"))
    monkeypatch.setattr(module.models, "update_video_progress", Mock())
    inserted: list[dict] = []
    monkeypatch.setattr(module.models, "insert_objects", lambda conn, vid, rows: inserted.extend(rows))
    track_rows: list[dict] = []
    monkeypatch.setattr(module.models, "insert_tracks", lambda conn, vid, rows: track_rows.extend(rows))
    return detector, inserted, track_rows


def test_static_footage_skips_detection_between_keyframes(monkeypatch):
    # 30 s of an unchanging scene at 4 fps: only the first frame and the 10 s keyframes run YOLO.
    still = np.full((48, 64, 3), 90, dtype=np.uint8)
    frames = [(i / 4, still) for i in range(120)]
    detector, _, _ = _pipeline_env(monkeypatch, frames, np.empty((0, 8)))
    monkeypatch.setattr(module, "SCENE_INTERVAL_SEC", 0)
    monkeypatch.setattr(module, "KEYFRAME_INTERVAL_SEC", 10.0)
    monkeypatch.setattr(module.clip_service, "embed_images", Mock(return_value=np.empty((0, 512))))
    stats = module.IndexingService()._run_pipeline(1, "sample.mp4", 30.0, INFO)
    assert stats.sampled == 120
    assert detector.detect.call_count <= 8  # first frame + hangover + 3 keyframes
    assert detector.detect.call_count >= 3


def test_crops_are_batched_gated_and_tracks_recorded(monkeypatch):
    rng = np.random.default_rng(0)
    frames = [(i / 4, rng.integers(0, 255, (48, 64, 3), dtype=np.uint8)) for i in range(12)]
    tracks = np.array([[4, 4, 40, 44, 1, 0.9, 0, 0]])
    _, inserted, track_rows = _pipeline_env(monkeypatch, frames, tracks)
    monkeypatch.setattr(module, "MOTION_GATING", False)
    monkeypatch.setattr(module, "SCENE_INTERVAL_SEC", 0)
    monkeypatch.setattr(module, "MIN_CROP_PX", 8)
    monkeypatch.setattr(module, "EMBED_MIN_GAP_SEC", 0.5)
    batches = Mock(side_effect=lambda images: np.tile(np.eye(1, 512, dtype=np.float32), (len(images), 1)))
    monkeypatch.setattr(module.clip_service, "embed_images", batches)
    stats = module.IndexingService()._run_pipeline(1, "sample.mp4", 3.0, INFO)
    # 3 s of footage, at most one embedding per 0.5 s for the single track.
    assert 1 <= stats.embedded <= 6
    # Identical vectors are stored once (embedding gate).
    assert len(inserted) == 1
    assert all(0.0 <= v <= 1.0 for v in inserted[0]["bounding_box"])
    assert track_rows == [dict(track_id=1, class_name="person", start_time=0.0,
                               end_time=pytest.approx(11 / 4 + 0.25), max_confidence=pytest.approx(0.9))]


def test_scene_embeddings_are_whole_frames(monkeypatch):
    frames = [(i / 4, np.full((48, 64, 3), (i * 37) % 255, dtype=np.uint8)) for i in range(40)]
    _, inserted, _ = _pipeline_env(monkeypatch, frames, np.empty((0, 8)))
    monkeypatch.setattr(module, "SCENE_INTERVAL_SEC", 3.0)
    monkeypatch.setattr(module, "MOTION_GATING", False)
    axes = iter(np.eye(64, 512, dtype=np.float32))
    monkeypatch.setattr(module.clip_service, "embed_images", Mock(side_effect=lambda imgs: np.stack([next(axes) for _ in imgs])))
    module.IndexingService()._run_pipeline(1, "sample.mp4", 10.0, INFO)
    assert {row["class_name"] for row in inserted} == {"scene"}
    assert all(row["bounding_box"] == [0.0, 0.0, 1.0, 1.0] for row in inserted)
    assert [row["timestamp"] for row in inserted][:2] == [0.0, 3.0]


def test_empty_decode_fails(monkeypatch):
    _pipeline_env(monkeypatch, [], np.empty((0, 8)))
    with pytest.raises(RuntimeError, match="No frames"):
        module.IndexingService()._run_pipeline(1, "sample.mp4", 10.0, INFO)


def test_cancelled_when_video_disappears(monkeypatch):
    frames = [(i / 4, np.zeros((48, 64, 3), dtype=np.uint8)) for i in range(20)]
    _pipeline_env(monkeypatch, frames, np.empty((0, 8)))
    monkeypatch.setattr(module.models, "get_video_status", Mock(return_value=None))
    ticks = iter(range(0, 1000, 5))
    monkeypatch.setattr(module.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(module.clip_service, "embed_images", Mock(return_value=np.empty((0, 512))))
    with pytest.raises(module.IndexingCancelled):
        module.IndexingService()._run_pipeline(1, "sample.mp4", 5.0, INFO)


def test_hash_gate_detects_color_changes_and_heartbeat():
    from app.ml.frame_gate import HashAppearanceGate

    gate = HashAppearanceGate(max_gap_sec=2)
    red = np.full((8, 8, 3), [0, 0, 255], dtype=np.uint8)
    blue = np.full((8, 8, 3), [255, 0, 0], dtype=np.uint8)
    assert gate.accept(1, red, 0).store
    assert not gate.accept(1, red, 0.5).store
    assert gate.accept(1, blue, 1).store
    assert gate.accept(1, blue, 3).reason == "heartbeat"


def test_square_letterbox_keeps_whole_crop():
    tall = np.zeros((300, 100, 3), dtype=np.uint8)
    image = module._square(tall)
    assert image.size == (224, 224)


def test_failure_after_delete_is_treated_as_cancel(monkeypatch, state):
    service = module.IndexingService()
    monkeypatch.setattr(service, "_run_pipeline", Mock(side_effect=RuntimeError("foreign key violation")))
    monkeypatch.setattr(module.models, "get_video_status", Mock(return_value=None))
    service.index_video(1)  # no exception, no "failed" status
    status, _, _ = state
    assert [call.args[2] for call in status.call_args_list] == ["processing"]
