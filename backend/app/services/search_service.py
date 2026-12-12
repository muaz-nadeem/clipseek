"""Question answering over indexed footage.

1. Parse the question into a visual description, an intent and a time filter.
2. Score every stored vector of the video(s) with CLIP in NumPy (a 1-hour CCTV
   index is a few thousand 512-d vectors: microseconds per query, no pgvector needed).
3. Keep only matches that prefer the query over generic background descriptions
   and over the bare object class ("a person" for "a person in a red jacket"). This
   rejects the "best of a bad lot" results raw similarity thresholds let through.
4. Turn matches into moments: the time span the matched object was on screen
   (from tracking), merged when they overlap.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

from app.config import (
    CLIP_PADDING_SEC,
    SCENE_INTERVAL_SEC,
    SEARCH_MIN_RELEVANCE,
    SEARCH_MIN_SCORE,
    SEARCH_SCORE_MARGIN,
    SEGMENT_MERGE_GAP_SEC,
)
from app.database import models
from app.database.connection import db_session
from app.services import indexing_service as indexing_module
from app.services.clip_service import clip_service
from app.services.query_parser import ParsedQuery, parse_query
from app.utils.index_policy import SCENE_CLASS
from app.utils.video import format_timestamp

_TEMPLATES = ("{}", "a photo of {}", "a CCTV camera image of {}", "security camera footage showing {}")
_GENERIC_NEGATIVES = (
    "a photo", "an empty scene", "a blurry security camera image", "a road", "a sidewalk",
    "a building", "a room", "a wall", "the floor", "trees", "a parking lot", "a dark image",
)
_LOGIT_SCALE = 100.0
# A matched object present longer than this is clipped to the matching observations.
_LONG_TRACK_SEC = 60.0
_HIT_CONTEXT_SEC = 3.0


def _with_article(text: str) -> str:
    lowered = text.lower()
    if lowered.startswith(("a ", "an ", "the ", "some ", "two ", "three ", "many ", "people", "cars")):
        return text
    if lowered.split()[0] in {"person", "man", "woman", "car", "truck", "bus", "dog", "cat", "bicycle",
                              "bike", "motorcycle", "child", "kid", "van", "vehicle", "bag", "backpack"}:
        return ("an " if lowered[0] in "aeiou" else "a ") + text
    return text


@lru_cache(maxsize=256)
def _query_vector(text: str) -> tuple[float, ...]:
    vectors = clip_service.embed_texts([template.format(text) for template in _TEMPLATES])
    mean = vectors.mean(axis=0)
    return tuple((mean / np.linalg.norm(mean)).tolist())


@lru_cache(maxsize=512)
def _text_vector(text: str) -> tuple[float, ...]:
    return tuple(clip_service.embed_text(text).tolist())


def _negatives(query_vec: np.ndarray, class_names: set[str]) -> np.ndarray:
    texts = list(_GENERIC_NEGATIVES) + [f"a photo of a {name}" for name in sorted(class_names) if name != SCENE_CLASS]
    vectors = np.array([_text_vector(text) for text in texts], dtype=np.float32)
    # A negative that says the same thing as the query would cancel every true match.
    return vectors[vectors @ query_vec < 0.88]


@dataclass
class _VideoIndex:
    version: object
    data: dict[str, np.ndarray]
    tracks: dict[int, tuple[float, float, str]]


@dataclass
class Moment:
    video_id: int
    start: float
    end: float
    match_time: float
    score: float
    relevance: float
    class_name: str
    bounding_box: list[float]
    track_ids: list[int] = field(default_factory=list)

    @property
    def label(self) -> str:
        if self.class_name == SCENE_CLASS:
            return "Scene"
        return self.class_name


@dataclass
class SearchAnswer:
    query: str
    interpreted: str
    intent: str
    answer: str
    moments: list[Moment]
    distinct_objects: int
    time_range: tuple[float | None, float | None]


class SearchService:
    def __init__(self) -> None:
        self._cache: dict[int, _VideoIndex] = {}
        self._lock = threading.Lock()
        indexing_module.index_listeners.append(self.invalidate)

    def invalidate(self, video_id: int) -> None:
        with self._lock:
            self._cache.pop(video_id, None)

    def _index_for(self, conn, video: models.VideoRecord) -> _VideoIndex:
        version = (video.indexed_at, video.object_count)
        with self._lock:
            cached = self._cache.get(video.id)
        if cached is not None and cached.version == version:
            return cached
        index = _VideoIndex(version, models.load_video_embeddings(conn, video.id), models.get_tracks(conn, video.id))
        with self._lock:
            self._cache[video.id] = index
        return index

    def search(
        self,
        query: str,
        *,
        user_id: int | None,
        video_id: int | None = None,
        top_k: int = 12,
        min_score: float = SEARCH_MIN_SCORE,
        min_relevance: float = SEARCH_MIN_RELEVANCE,
        class_names: list[str] | None = None,
    ) -> SearchAnswer:
        parsed = parse_query(query)
        if class_names:
            parsed.class_names = class_names
        with db_session() as conn:
            if video_id is not None:
                video = models.get_video(conn, video_id)
                if video is None or (user_id is not None and video.user_id is not None and video.user_id != user_id):
                    raise LookupError("Video not found")
                videos = [video]
            else:
                videos = models.list_videos(conn, limit=500, user_id=user_id)
            ready = [video for video in videos if video.status == "completed"]
            if not ready:
                message = ("This video is still being indexed. Ask again when it is ready."
                           if videos else "Upload a video first.")
                return SearchAnswer(query, parsed.visual, parsed.intent, message, [], 0, (parsed.start, parsed.end))
            indexes = [(video, self._index_for(conn, video)) for video in ready]

        query_vec = np.asarray(_query_vector(_with_article(parsed.visual)), dtype=np.float32)
        moments: list[Moment] = []
        objects: set[tuple[int, int]] = set()
        time_range: tuple[float | None, float | None] = (parsed.start, parsed.end)
        for video, index in indexes:
            time_range = parsed.resolve_range(video.duration)
            found, tracks = self._search_video(video, index, parsed, query_vec, time_range, min_score, min_relevance)
            moments.extend(found)
            objects.update((video.id, track) for track in tracks)

        moments.sort(key=lambda m: m.score, reverse=True)
        moments = moments[:top_k]
        grayscale = any(video.grayscale for video, _ in indexes)
        answer = _compose_answer(parsed, moments, len(objects), grayscale)
        return SearchAnswer(query, parsed.visual, parsed.intent, answer, moments, len(objects), time_range)

    def _search_video(
        self,
        video: models.VideoRecord,
        index: _VideoIndex,
        parsed: ParsedQuery,
        query_vec: np.ndarray,
        time_range: tuple[float | None, float | None],
        min_score: float,
        min_relevance: float,
    ) -> tuple[list[Moment], set[int]]:
        data = index.data
        if not len(data["timestamp"]):
            return [], set()
        mask = np.ones(len(data["timestamp"]), dtype=bool)
        start, end = time_range
        if start is not None:
            mask &= data["timestamp"] >= start
        if end is not None:
            mask &= data["timestamp"] <= end
        if parsed.class_names:
            allowed = set(parsed.class_names) | {SCENE_CLASS}
            mask &= np.isin(data["class_name"], list(allowed))
        if not mask.any():
            return [], set()

        rows = np.flatnonzero(mask)
        embeddings = data["embedding"][rows]
        scores = embeddings @ query_vec
        candidates = rows[scores >= min_score]
        if not len(candidates):
            return [], set()
        scores = data["embedding"][candidates] @ query_vec

        # Relevance: softmax of the query against background/class descriptions.
        negatives = _negatives(query_vec, set(data["class_name"][candidates]))
        relevance = np.ones_like(scores)
        if len(negatives):
            negative_scores = data["embedding"][candidates] @ negatives.T
            logits = np.concatenate([scores[:, None], negative_scores], axis=1) * _LOGIT_SCALE
            logits -= logits.max(axis=1, keepdims=True)
            probabilities = np.exp(logits)
            relevance = probabilities[:, 0] / probabilities.sum(axis=1)
        keep = relevance >= min_relevance
        candidates, scores, relevance = candidates[keep], scores[keep], relevance[keep]
        if not len(candidates):
            return [], set()

        # Group by object track (scene rows stand alone) and keep each track's best view.
        groups: dict[tuple[int, int], list[int]] = {}
        for position, row in enumerate(candidates):
            track = int(data["track_id"][row])
            key = (track, 0) if track >= 0 else (track, row)
            groups.setdefault(key, []).append(position)
        best_score = float(scores.max())
        duration = video.duration or float(data["timestamp"].max()) + 1.0

        raw_moments: list[Moment] = []
        matched_tracks: set[int] = set()
        for (track, _), positions in groups.items():
            top = max(positions, key=lambda p: scores[p])
            if scores[top] < best_score - SEARCH_SCORE_MARGIN:
                continue
            row = candidates[top]
            hit_times = data["timestamp"][candidates[positions]]
            class_name = str(data["class_name"][row])
            if track >= 0:
                matched_tracks.add(track)
                span = index.tracks.get(track)
                seg_start, seg_end = (span[0], span[1]) if span else (hit_times.min(), hit_times.max())
                if seg_end - seg_start > _LONG_TRACK_SEC:
                    seg_start = max(seg_start, hit_times.min() - _HIT_CONTEXT_SEC)
                    seg_end = min(seg_end, hit_times.max() + _HIT_CONTEXT_SEC)
            else:
                half = max(SCENE_INTERVAL_SEC, 2.0) / 2
                seg_start, seg_end = hit_times.min() - half, hit_times.max() + half
            seg_start = max(0.0, seg_start - CLIP_PADDING_SEC)
            seg_end = min(duration, seg_end + CLIP_PADDING_SEC)
            if start is not None:
                seg_start = max(seg_start, start)
            if end is not None:
                seg_end = min(seg_end, end)
            if seg_end - seg_start < 1.0:
                seg_end = min(duration, seg_start + 1.0)
            raw_moments.append(Moment(
                video_id=video.id, start=float(seg_start), end=float(seg_end),
                match_time=float(data["timestamp"][row]), score=float(scores[top]),
                relevance=float(relevance[top]), class_name=class_name,
                bounding_box=[float(x) for x in data["bbox"][row]],
                track_ids=[track] if track >= 0 else [],
            ))
        return _merge(raw_moments), matched_tracks


def _merge(moments: list[Moment]) -> list[Moment]:
    """Merge overlapping or nearly touching moments; the strongest match represents the group."""
    merged: list[Moment] = []
    for moment in sorted(moments, key=lambda m: m.start):
        last = merged[-1] if merged else None
        if last is not None and moment.start <= last.end + SEGMENT_MERGE_GAP_SEC:
            tracks = sorted(set(last.track_ids) | set(moment.track_ids))
            if moment.score > last.score:
                moment.start, moment.end = last.start, max(last.end, moment.end)
                moment.track_ids = tracks
                merged[-1] = moment
            else:
                last.end = max(last.end, moment.end)
                last.track_ids = tracks
            continue
        merged.append(moment)
    return merged


def _range_text(time_range: tuple[float | None, float | None]) -> str:
    start, end = time_range
    if start is not None and end is not None:
        return f" between {format_timestamp(start)} and {format_timestamp(end)}"
    if start is not None:
        return f" after {format_timestamp(start)}"
    if end is not None:
        return f" before {format_timestamp(end)}"
    return ""


def _compose_answer(parsed: ParsedQuery, moments: list[Moment], distinct: int, grayscale: bool) -> str:
    subject = parsed.visual
    where = _range_text((parsed.start, parsed.end))
    if not moments:
        text = f"No clear match for “{subject}”{where}."
        if parsed.intent == "yesno":
            text = f"No — I couldn't find “{subject}”{where}."
        elif parsed.intent == "count":
            text = f"0 — nothing matching “{subject}”{where}."
        text += " Try describing what is visible, e.g. colour, clothing, or vehicle type."
    else:
        chronological = sorted(moments, key=lambda m: m.start)
        first = chronological[0]
        count = len(moments)
        plural = "moment" if count == 1 else "moments"
        times = ", ".join(format_timestamp(m.start) for m in chronological[:5]) + ("…" if count > 5 else "")
        if parsed.intent == "count":
            if distinct:
                text = (f"About {distinct} distinct {'match' if distinct == 1 else 'matches'} for “{subject}”{where}, "
                        f"across {count} {plural}. Counts come from object tracking and can be off when people overlap.")
            else:
                text = f"{count} {plural} match “{subject}”{where}."
        elif parsed.intent == "when":
            text = f"First at {format_timestamp(first.start)}. {count} matching {plural}: {times}."
        elif parsed.intent == "yesno":
            text = f"Yes — {count} matching {plural}{where}, first at {format_timestamp(first.start)}."
        else:
            text = f"Found {count} matching {plural} for “{subject}”{where}: {times}."
    if grayscale and parsed.colors:
        text += " Note: this footage is mostly black-and-white (night/IR), so colours can't be judged reliably."
    return text


search_service = SearchService()
