"""Database access for users, videos, and objects."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
import psycopg

from app.database.connection import uses_pgvector


@dataclass
class UserRecord:
    id: int
    email: str
    password_hash: str
    created_at: datetime


@dataclass
class VideoRecord:
    id: int
    filename: str
    stored_path: str
    status: str
    duration: float | None
    error_message: str | None
    created_at: datetime
    indexed_at: datetime | None
    user_id: int | None = None
    progress: float = 0.0
    object_count: int = 0
    grayscale: bool = False
    playable: bool = True
    width: int | None = None
    height: int | None = None
    index_seconds: float | None = None


VIDEO_COLUMNS = """id, filename, stored_path, status, duration,
    error_message, created_at, indexed_at, user_id,
    COALESCE(progress, 0), COALESCE(object_count, 0),
    COALESCE(grayscale, FALSE), COALESCE(playable, TRUE), width, height, index_seconds"""


def _video_from_row(row: tuple) -> VideoRecord:
    extra = list(row[11:16]) + [None] * (5 - len(row[11:16]))
    return VideoRecord(
        id=row[0],
        filename=row[1],
        stored_path=row[2],
        status=row[3],
        duration=row[4],
        error_message=row[5],
        created_at=row[6],
        indexed_at=row[7],
        user_id=row[8] if len(row) > 8 else None,
        progress=float(row[9] or 0) if len(row) > 9 else 0.0,
        object_count=int(row[10] or 0) if len(row) > 10 else 0,
        grayscale=bool(extra[0]) if extra[0] is not None else False,
        playable=bool(extra[1]) if extra[1] is not None else True,
        width=extra[2],
        height=extra[3],
        index_seconds=extra[4],
    )


def create_user(conn: psycopg.Connection, email: str, password_hash: str) -> UserRecord:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO users (email, password_hash)
            VALUES (%s, %s)
            RETURNING id, email, password_hash, created_at
            """,
            (email.lower().strip(), password_hash),
        )
        row = cur.fetchone()
    return UserRecord(*row)


def get_user_by_email(conn: psycopg.Connection, email: str) -> UserRecord | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, email, password_hash, created_at
            FROM users
            WHERE email = %s
            """,
            (email.lower().strip(),),
        )
        row = cur.fetchone()
    return UserRecord(*row) if row else None


def get_user_by_id(conn: psycopg.Connection, user_id: int) -> UserRecord | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, email, password_hash, created_at
            FROM users
            WHERE id = %s
            """,
            (user_id,),
        )
        row = cur.fetchone()
    return UserRecord(*row) if row else None


def create_video(
    conn: psycopg.Connection,
    filename: str,
    stored_path: str,
    *,
    user_id: int | None = None,
    status: str = "queued",
) -> VideoRecord:
    with conn.cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO videos (filename, stored_path, status, user_id)
            VALUES (%s, %s, %s, %s)
            RETURNING {VIDEO_COLUMNS}
            """,
            (filename, stored_path, status, user_id),
        )
        row = cur.fetchone()
    return _video_from_row(row)


def get_video(conn: psycopg.Connection, video_id: int) -> VideoRecord | None:
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT {VIDEO_COLUMNS}
            FROM videos
            WHERE id = %s
            """,
            (video_id,),
        )
        row = cur.fetchone()
    return _video_from_row(row) if row else None


def list_videos(
    conn: psycopg.Connection,
    limit: int = 50,
    *,
    user_id: int | None = None,
) -> list[VideoRecord]:
    with conn.cursor() as cur:
        if user_id is None:
            cur.execute(
                f"""
                SELECT {VIDEO_COLUMNS}
                FROM videos
                ORDER BY id DESC
                LIMIT %s
                """,
                (limit,),
            )
        else:
            cur.execute(
                f"""
                SELECT {VIDEO_COLUMNS}
                FROM videos
                WHERE user_id = %s
                ORDER BY id DESC
                LIMIT %s
                """,
                (user_id, limit),
            )
        rows = cur.fetchall()
    return [_video_from_row(row) for row in rows]


def update_video_status(
    conn: psycopg.Connection,
    video_id: int,
    status: str,
    *,
    duration: float | None = None,
    error_message: str | None = None,
    mark_indexed: bool = False,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE videos
            SET status = %s,
                duration = COALESCE(%s, duration),
                error_message = %s,
                indexed_at = CASE WHEN %s THEN NOW() ELSE indexed_at END
            WHERE id = %s
            """,
            (status, duration, error_message, mark_indexed, video_id),
        )


def update_video_progress(
    conn: psycopg.Connection,
    video_id: int,
    progress: float,
    *,
    object_count: int | None = None,
) -> None:
    with conn.cursor() as cur:
        if object_count is None:
            cur.execute(
                "UPDATE videos SET progress = %s WHERE id = %s",
                (progress, video_id),
            )
        else:
            cur.execute(
                "UPDATE videos SET progress = %s, object_count = %s WHERE id = %s",
                (progress, object_count, video_id),
            )


def count_active_jobs(conn: psycopg.Connection, user_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*) FROM videos
            WHERE user_id = %s AND status IN ('queued', 'processing')
            """,
            (user_id,),
        )
        return int(cur.fetchone()[0])


def list_unfinished_video_ids(conn: psycopg.Connection) -> list[int]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id FROM videos
            WHERE status IN ('queued', 'processing')
            ORDER BY id
            """
        )
        return [int(row[0]) for row in cur.fetchall()]


def delete_video(conn: psycopg.Connection, video_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM objects WHERE video_id = %s", (video_id,))
        cur.execute("DELETE FROM videos WHERE id = %s", (video_id,))


def delete_user(conn: psycopg.Connection, user_id: int) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT stored_path FROM videos WHERE user_id = %s", (user_id,))
        paths = [row[0] for row in cur.fetchall()]
        cur.execute("DELETE FROM videos WHERE user_id = %s", (user_id,))
        cur.execute("DELETE FROM users WHERE id = %s", (user_id,))
    return paths


def create_refresh_token(
    conn: psycopg.Connection,
    user_id: int,
    token_hash: str,
    expires_at,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO refresh_tokens (user_id, token_hash, expires_at)
            VALUES (%s, %s, %s)
            """,
            (user_id, token_hash, expires_at),
        )


def get_refresh_token(conn: psycopg.Connection, token_hash: str):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, user_id, expires_at, revoked
            FROM refresh_tokens
            WHERE token_hash = %s
            """,
            (token_hash,),
        )
        return cur.fetchone()


def revoke_refresh_token(conn: psycopg.Connection, token_hash: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE refresh_tokens SET revoked = TRUE WHERE token_hash = %s",
            (token_hash,),
        )


def revoke_user_refresh_tokens(conn: psycopg.Connection, user_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE refresh_tokens SET revoked = TRUE WHERE user_id = %s",
            (user_id,),
        )


def create_password_reset(
    conn: psycopg.Connection,
    user_id: int,
    token_hash: str,
    expires_at,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO password_reset_tokens (user_id, token_hash, expires_at)
            VALUES (%s, %s, %s)
            """,
            (user_id, token_hash, expires_at),
        )


def consume_password_reset(conn: psycopg.Connection, token_hash: str) -> int | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, user_id, expires_at, used
            FROM password_reset_tokens
            WHERE token_hash = %s
            """,
            (token_hash,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        token_id, user_id, expires_at, used = row
        if used:
            return None
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at < now:
            return None
        cur.execute("UPDATE password_reset_tokens SET used = TRUE WHERE id = %s", (token_id,))
        return int(user_id)


def update_password(conn: psycopg.Connection, user_id: int, password_hash: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE users SET password_hash = %s WHERE id = %s",
            (password_hash, user_id),
        )


def set_video_metadata(
    conn: psycopg.Connection,
    video_id: int,
    *,
    duration: float | None = None,
    width: int | None = None,
    height: int | None = None,
    playable: bool | None = None,
    grayscale: bool | None = None,
    index_seconds: float | None = None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE videos SET
                duration = COALESCE(%s, duration),
                width = COALESCE(%s, width),
                height = COALESCE(%s, height),
                playable = COALESCE(%s, playable),
                grayscale = COALESCE(%s, grayscale),
                index_seconds = COALESCE(%s, index_seconds)
            WHERE id = %s
            """,
            (duration, width, height, playable, grayscale, index_seconds, video_id),
        )


def get_video_status(conn: psycopg.Connection, video_id: int) -> str | None:
    with conn.cursor() as cur:
        cur.execute("SELECT status FROM videos WHERE id = %s", (video_id,))
        row = cur.fetchone()
    return row[0] if row else None


def delete_objects_for_video(conn: psycopg.Connection, video_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM objects WHERE video_id = %s", (video_id,))
        cur.execute("DELETE FROM tracks WHERE video_id = %s", (video_id,))


def _embedding_param(embedding: np.ndarray) -> Any:
    emb = np.asarray(embedding, dtype=np.float32)
    if uses_pgvector():
        from pgvector.psycopg import Vector

        return Vector(emb.tolist())
    return emb.tolist()


def insert_objects(conn: psycopg.Connection, video_id: int, rows: list[dict]) -> None:
    """Bulk insert; each row has track_id, class_name, confidence, timestamp,
    frame_number, bounding_box (normalized 0-1) and embedding."""
    if not rows:
        return
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO objects (
                video_id, track_id, class_name, confidence,
                timestamp, frame_number, bounding_box, embedding
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            [
                (
                    video_id, row["track_id"], row["class_name"], row["confidence"],
                    row["timestamp"], row["frame_number"], row["bounding_box"],
                    _embedding_param(row["embedding"]),
                )
                for row in rows
            ],
        )


def insert_object(conn: psycopg.Connection, *, video_id: int, embedding: np.ndarray, **row: Any) -> None:
    insert_objects(conn, video_id, [{**row, "embedding": embedding}])


def insert_tracks(conn: psycopg.Connection, video_id: int, tracks: list[dict]) -> None:
    if not tracks:
        return
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO tracks (video_id, track_id, class_name, start_time, end_time, max_confidence)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (video_id, track_id) DO UPDATE SET
                class_name = EXCLUDED.class_name,
                start_time = LEAST(tracks.start_time, EXCLUDED.start_time),
                end_time = GREATEST(tracks.end_time, EXCLUDED.end_time),
                max_confidence = GREATEST(tracks.max_confidence, EXCLUDED.max_confidence)
            """,
            [
                (video_id, t["track_id"], t["class_name"], t["start_time"], t["end_time"], t["max_confidence"])
                for t in tracks
            ],
        )


def get_tracks(conn: psycopg.Connection, video_id: int) -> dict[int, tuple[float, float, str]]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT track_id, start_time, end_time, class_name FROM tracks WHERE video_id = %s",
            (video_id,),
        )
        return {int(r[0]): (float(r[1]), float(r[2]), r[3]) for r in cur.fetchall()}


def load_video_embeddings(conn: psycopg.Connection, video_id: int) -> dict[str, np.ndarray]:
    """All stored vectors of one video as NumPy arrays, for in-process scoring."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, track_id, class_name, confidence, timestamp, bounding_box, embedding
            FROM objects WHERE video_id = %s ORDER BY timestamp
            """,
            (video_id,),
        )
        rows = cur.fetchall()
    if not rows:
        return {
            "object_id": np.empty(0, dtype=np.int64), "track_id": np.empty(0, dtype=np.int64),
            "class_name": np.empty(0, dtype=object), "confidence": np.empty(0, dtype=np.float32),
            "timestamp": np.empty(0, dtype=np.float64), "bbox": np.empty((0, 4), dtype=np.float32),
            "embedding": np.empty((0, 512), dtype=np.float32),
        }
    return {
        "object_id": np.array([r[0] for r in rows], dtype=np.int64),
        "track_id": np.array([r[1] for r in rows], dtype=np.int64),
        "class_name": np.array([r[2] for r in rows], dtype=object),
        "confidence": np.array([r[3] for r in rows], dtype=np.float32),
        "timestamp": np.array([r[4] for r in rows], dtype=np.float64),
        "bbox": np.array([list(r[5]) for r in rows], dtype=np.float32),
        "embedding": np.array([np.asarray(r[6], dtype=np.float32) for r in rows], dtype=np.float32),
    }
