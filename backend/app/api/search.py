"""Ask a question about indexed footage."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool

from app.api.deps import get_current_user
from app.api.schemas import Moment, SearchRequest, SearchResponse
from app.database import models
from app.services.auth_service import create_media_token
from app.services.search_service import search_service
from app.utils.video import format_timestamp

router = APIRouter(tags=["search"])


@router.post("/search", response_model=SearchResponse)
async def search(
    body: SearchRequest,
    user: models.UserRecord = Depends(get_current_user),
) -> SearchResponse:
    if not body.query.strip():
        raise HTTPException(status_code=422, detail="Ask a question or describe what to find")
    try:
        result = await run_in_threadpool(
            search_service.search, body.query, user_id=user.id, video_id=body.video_id,
            top_k=body.top_k, min_score=body.min_score, class_names=body.class_names,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    tokens: dict[int, str] = {}

    def token_for(video_id: int) -> str:
        if video_id not in tokens:
            tokens[video_id] = create_media_token(user_id=user.id, video_id=video_id)
        return tokens[video_id]

    return SearchResponse(
        query=result.query,
        interpreted_query=result.interpreted,
        intent=result.intent,
        answer=result.answer,
        distinct_objects=result.distinct_objects,
        time_range=list(result.time_range),
        results=[
            Moment(
                video_id=m.video_id, start=m.start, end=m.end,
                start_label=format_timestamp(m.start), end_label=format_timestamp(m.end),
                match_time=m.match_time, score=m.score, relevance=m.relevance,
                class_name=m.class_name, label=m.label, track_ids=m.track_ids,
                bounding_box=m.bounding_box,
                frame_url=f"/videos/{m.video_id}/frame?t={m.match_time:.2f}&token={token_for(m.video_id)}",
                clip_url=f"/clips?video_id={m.video_id}&start={m.start:.3f}&end={m.end:.3f}&token={token_for(m.video_id)}",
            )
            for m in result.moments
        ],
    )
