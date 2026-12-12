"""Transcoded clip fallback for footage browsers cannot play directly."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps import _bearer, get_media_owner
from app.services.clip_extract_service import clip_extract_service

router = APIRouter(tags=["clips"])


@router.get("/clips")
async def get_clip(
    video_id: int = Query(...),
    start: float = Query(..., ge=0),
    end: float = Query(...),
    token: str | None = Query(None),
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
):
    get_media_owner(video_id, token, creds)
    try:
        path = await run_in_threadpool(clip_extract_service.extract_clip, video_id, start, end)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Clip extraction failed: {exc}") from exc

    return FileResponse(path, media_type="video/webm", filename=path.name)
