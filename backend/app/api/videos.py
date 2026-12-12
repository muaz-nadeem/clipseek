"""Video status, list, re-index, delete, and media (stream / frame) endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps import _bearer, get_current_user, get_media_owner
from app.api.schemas import VideoListResponse, VideoStatusResponse
from app.config import THUMBS_DIR
from app.database import models
from app.database.connection import db_session
from app.services.auth_service import create_media_token
from app.services.storage import get_storage, playback_path, remove_derived_media
from app.utils.video import grab_frame_jpeg
from app.workers.queue import enqueue_indexing

router = APIRouter(prefix="/videos", tags=["videos"])

_MEDIA_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}


def _to_status(video: models.VideoRecord, user_id: int | None = None) -> VideoStatusResponse:
    token = create_media_token(user_id=user_id or video.user_id or 0, video_id=video.id)
    return VideoStatusResponse(
        video_id=video.id,
        filename=video.filename,
        status=video.status,
        duration=video.duration,
        error_message=video.error_message,
        created_at=video.created_at,
        indexed_at=video.indexed_at,
        progress=video.progress,
        object_count=video.object_count,
        width=video.width,
        height=video.height,
        grayscale=video.grayscale,
        playable=video.playable,
        index_seconds=video.index_seconds,
        stream_url=f"/videos/{video.id}/stream?token={token}",
        media_token=token,
    )


@router.get("/", response_model=VideoListResponse)
def list_videos(user: models.UserRecord = Depends(get_current_user)) -> VideoListResponse:
    with db_session() as conn:
        videos = models.list_videos(conn, user_id=user.id)
    return VideoListResponse(videos=[_to_status(v, user.id) for v in videos])


@router.get("/{video_id}", response_model=VideoStatusResponse)
def get_video(
    video_id: int,
    user: models.UserRecord = Depends(get_current_user),
) -> VideoStatusResponse:
    with db_session() as conn:
        video = models.get_video(conn, video_id)
        if video is None or (video.user_id is not None and video.user_id != user.id):
            raise HTTPException(status_code=404, detail="Video not found")
    return _to_status(video, user.id)


@router.post("/{video_id}/index", response_model=VideoStatusResponse)
def reindex_video(
    video_id: int,
    user: models.UserRecord = Depends(get_current_user),
) -> VideoStatusResponse:
    with db_session() as conn:
        video = models.get_video(conn, video_id)
        if video is None or (video.user_id is not None and video.user_id != user.id):
            raise HTTPException(status_code=404, detail="Video not found")
        if video.status in {"queued", "processing"}:
            raise HTTPException(status_code=409, detail="This video is already being indexed")
        models.update_video_status(conn, video_id, "queued", error_message=None)
        models.update_video_progress(conn, video_id, 0.0)

    try:
        enqueue_indexing(video_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    with db_session() as conn:
        video = models.get_video(conn, video_id)
    assert video is not None
    return _to_status(video, user.id)


@router.delete("/{video_id}")
def delete_video(
    video_id: int,
    user: models.UserRecord = Depends(get_current_user),
) -> dict:
    """Deleting a video that is still indexing also cancels its indexing job."""
    storage = get_storage()
    with db_session() as conn:
        video = models.get_video(conn, video_id)
        if video is None or (video.user_id is not None and video.user_id != user.id):
            raise HTTPException(status_code=404, detail="Video not found")
        stored = video.stored_path
        models.delete_video(conn, video_id)
    local = storage.local_path(stored, "videos")
    remove_derived_media(video_id, local)
    try:
        storage.delete(stored)
    except OSError:
        # Windows keeps files locked while the indexer still reads them; the indexer
        # notices the deletion within seconds and the file is orphaned, not served.
        pass
    from app.services.search_service import search_service

    search_service.invalidate(video_id)
    return {"ok": True}


@router.get("/{video_id}/stream")
def stream_video(
    video_id: int,
    token: str | None = Query(None),
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
):
    """Range-capable original (or browser-friendly copy) so the player can seek freely."""
    video = get_media_owner(video_id, token, creds)
    source = get_storage().local_path(video.stored_path, "videos")
    copy = playback_path(source)
    path = copy if copy.exists() else source
    if not path.exists():
        raise HTTPException(status_code=404, detail="Video file missing")
    media_type = _MEDIA_TYPES.get(path.suffix.lower())
    if media_type is None:
        raise HTTPException(status_code=415, detail="This format can't play in a browser yet")
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, max-age=3600"})


@router.get("/{video_id}/frame")
async def video_frame(
    video_id: int,
    t: float = Query(..., ge=0),
    token: str | None = Query(None),
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
):
    """JPEG thumbnail of the frame at `t` seconds (cached)."""
    video = get_media_owner(video_id, token, creds)
    if video.duration is not None:
        t = min(t, max(video.duration - 0.05, 0.0))
    cache = THUMBS_DIR / f"video{video_id}_{t:.2f}.jpg"
    if not cache.exists():
        source = get_storage().local_path(video.stored_path, "videos")
        if not source.exists():
            raise HTTPException(status_code=404, detail="Video file missing")
        try:
            data = await run_in_threadpool(grab_frame_jpeg, str(source), t)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        THUMBS_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(data)
    return Response(cache.read_bytes(), media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=86400"})
