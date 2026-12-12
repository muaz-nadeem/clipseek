"""Pydantic request/response schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.config import SEARCH_MIN_SCORE


class HealthResponse(BaseModel):
    status: str
    env: str
    database: bool
    redis: bool
    pgvector: bool
    storage: str


class VideoUploadResponse(BaseModel):
    video_id: int
    filename: str
    status: str


class VideoStatusResponse(BaseModel):
    video_id: int
    filename: str
    status: str
    duration: float | None = None
    error_message: str | None = None
    created_at: datetime
    indexed_at: datetime | None = None
    progress: float = 0.0
    object_count: int = 0
    width: int | None = None
    height: int | None = None
    grayscale: bool = False
    playable: bool = True
    index_seconds: float | None = None
    # Token-bearing URLs for <video>/<img> elements, which cannot send auth headers.
    stream_url: str | None = None
    media_token: str | None = None


class VideoListResponse(BaseModel):
    videos: list[VideoStatusResponse]


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    video_id: int | None = None
    top_k: int = Field(12, ge=1, le=50)
    class_names: list[str] | None = None
    min_score: float = Field(SEARCH_MIN_SCORE, ge=0.0, le=1.0)


class Moment(BaseModel):
    video_id: int
    start: float
    end: float
    start_label: str
    end_label: str
    match_time: float
    score: float
    relevance: float
    class_name: str
    label: str
    track_ids: list[int]
    # Normalized [x1, y1, x2, y2] in 0..1 of the matched object at match_time.
    bounding_box: list[float]
    frame_url: str
    clip_url: str


class SearchResponse(BaseModel):
    query: str
    interpreted_query: str
    intent: str
    answer: str
    distinct_objects: int
    time_range: list[float | None]
    results: list[Moment]


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=8)


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user_id: int
    email: str


class RefreshRequest(BaseModel):
    refresh_token: str


class PasswordResetRequest(BaseModel):
    email: str


class PasswordResetConfirm(BaseModel):
    token: str
    password: str = Field(..., min_length=8)


class UserResponse(BaseModel):
    user_id: int
    email: str
