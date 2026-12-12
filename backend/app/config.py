"""Application settings. Production fails fast on missing secrets."""

from __future__ import annotations

import os
from pathlib import Path

_env_file = Path(__file__).resolve().parent.parent / ".env"
if _env_file.exists():
    try:
        from dotenv import load_dotenv

        load_dotenv(_env_file)
    except ImportError:
        pass


def _bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _csv(name: str, default: str = "") -> list[str]:
    raw = os.environ.get(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


ROOT_DIR = Path(__file__).resolve().parent.parent
APP_DIR = Path(__file__).resolve().parent
STORAGE_DIR = Path(os.environ.get("IVS_STORAGE_DIR", ROOT_DIR / "storage"))
MODELS_DIR = ROOT_DIR / "models"
SAMPLES_DIR = ROOT_DIR / "samples"
VIDEOS_DIR = STORAGE_DIR / "videos"
CLIPS_DIR = STORAGE_DIR / "clips"
THUMBS_DIR = STORAGE_DIR / "thumbs"

ENV = os.environ.get("IVS_ENV", "development").strip().lower()
IS_PRODUCTION = ENV in {"production", "prod"}
# Temporary local testing mode. Production always requires authentication.
DEV_AUTH_BYPASS = ENV == "development" and _bool("IVS_DEV_AUTH_BYPASS", False)

DATABASE_URL = os.environ.get(
    "IVS_DATABASE_URL",
    "dbname=intelligent_video_search user=postgres host=localhost",
)
REDIS_URL = os.environ.get("IVS_REDIS_URL", "redis://localhost:6379/0")
REQUIRE_REDIS = _bool("IVS_REQUIRE_REDIS", False)
REQUIRE_PGVECTOR = _bool("IVS_REQUIRE_PGVECTOR", False)

JWT_SECRET = os.environ.get("IVS_JWT_SECRET", "dev-change-me-ivs-secret")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_MINUTES = int(os.environ.get("IVS_JWT_EXPIRE_MINUTES", "30" if IS_PRODUCTION else "10080"))
JWT_REFRESH_DAYS = int(os.environ.get("IVS_JWT_REFRESH_DAYS", "14"))

CORS_ORIGINS = _csv(
    "IVS_CORS_ORIGINS",
    "http://127.0.0.1:5173,http://localhost:5173",
)

YOLO_MODEL = os.environ.get("IVS_YOLO_MODEL", str(MODELS_DIR / "yolov8n.pt"))
# auto: use an OpenVINO export on CPU when the openvino package is installed (2-3x faster on Intel).
YOLO_BACKEND = os.environ.get("IVS_YOLO_BACKEND", "auto").strip().lower()
YOLO_IMGSZ = max(int(os.environ.get("IVS_YOLO_IMGSZ", "640")), 160)
YOLO_CONF = float(os.environ.get("IVS_YOLO_CONF", "0.3"))
CLIP_MODEL = os.environ.get("IVS_CLIP_MODEL", "openai/clip-vit-base-patch32")
# Avoid oversubscribing small CPUs; shared by YOLO and CLIP.
TORCH_THREADS = max(int(os.environ.get("IVS_TORCH_THREADS", str(min(4, os.cpu_count() or 1)))), 1)

# --- Indexing (tuned for fixed CCTV cameras, still correct for moving cameras) ---
# Frames per second decoded for analysis. Motion gating decides which of them reach YOLO.
INDEX_TARGET_FPS = max(float(os.environ.get("IVS_INDEX_TARGET_FPS", "4")), 0.2)
# Decoded frames are downscaled to at most this width before any analysis.
INDEX_MAX_WIDTH = max(int(os.environ.get("IVS_INDEX_MAX_WIDTH", "1280")), 320)
# Skip YOLO on frames where nothing moves; 0 disables motion gating (every sampled frame is detected).
MOTION_GATING = _bool("IVS_MOTION_GATING", True)
# Minimum moving area, as a fraction of the frame, to count as activity.
MOTION_MIN_AREA = float(os.environ.get("IVS_MOTION_MIN_AREA", "0.0015"))
# Keep detecting this long after motion stops so tracks end cleanly.
MOTION_HANGOVER_SEC = float(os.environ.get("IVS_MOTION_HANGOVER_SEC", "1.0"))
# Run detection at least this often even without motion, so parked/static objects are indexed.
KEYFRAME_INTERVAL_SEC = max(float(os.environ.get("IVS_KEYFRAME_INTERVAL_SEC", "10")), 1.0)
CLIP_BATCH_SIZE = max(int(os.environ.get("IVS_CLIP_BATCH_SIZE", "16")), 1)
EMBED_MIN_GAP_SEC = max(float(os.environ.get("IVS_EMBED_MIN_GAP_SEC", "0.75")), 0.0)
EMBED_HEARTBEAT_SEC = max(float(os.environ.get("IVS_EMBED_HEARTBEAT_SEC", "4")), EMBED_MIN_GAP_SEC)
# Objects smaller than this (pixels, either side) are tracked but not embedded; CLIP cannot read them.
MIN_CROP_PX = max(int(os.environ.get("IVS_MIN_CROP_PX", "20")), 4)
# Whole-frame CLIP check interval; 0 disables scene embeddings.
SCENE_INTERVAL_SEC = max(float(os.environ.get("IVS_SCENE_INTERVAL_SEC", "3")), 0.0)
CHANGE_THRESHOLD = float(os.environ.get("IVS_CHANGE_THRESHOLD", "0.92"))
MAX_GAP_SEC = float(os.environ.get("IVS_MAX_GAP_SEC", "20"))
WARM_MODELS = _bool("IVS_WARM_MODELS", True)
MAX_ACTIVE_INDEX_JOBS = int(os.environ.get("IVS_MAX_ACTIVE_INDEX_JOBS", "3"))

# --- Search ---
CLIP_PADDING_SEC = float(os.environ.get("IVS_CLIP_PADDING_SEC", "1.5"))
SEARCH_MIN_SCORE = float(os.environ.get("IVS_SEARCH_MIN_SCORE", "0.20"))
SEARCH_SCORE_MARGIN = max(float(os.environ.get("IVS_SEARCH_SCORE_MARGIN", "0.05")), 0.0)
# Minimum probability that a match prefers the query over generic "background" descriptions.
SEARCH_MIN_RELEVANCE = float(os.environ.get("IVS_SEARCH_MIN_RELEVANCE", "0.55"))
# Matches closer than this (seconds) in the same video are merged into one moment.
SEGMENT_MERGE_GAP_SEC = float(os.environ.get("IVS_SEGMENT_MERGE_GAP_SEC", "2.0"))
MEDIA_TOKEN_HOURS = int(os.environ.get("IVS_MEDIA_TOKEN_HOURS", "12"))

ALLOWED_VIDEO_EXTENSIONS = {
    ".mp4", ".m4v", ".mov", ".avi", ".mkv", ".webm", ".wmv", ".flv", ".3gp",
    ".ts", ".mts", ".m2ts", ".mpg", ".mpeg", ".h264", ".264", ".h265", ".265", ".hevc", ".dav",
}
MAX_UPLOAD_BYTES = int(os.environ.get("IVS_MAX_UPLOAD_BYTES", str(4 * 1024 * 1024 * 1024)))
# CCTV exports are long; motion gating keeps hour-long footage practical.
MAX_DURATION_SEC = float(os.environ.get("IVS_MAX_DURATION_SEC", str(3 * 3600)))

S3_BUCKET = os.environ.get("IVS_S3_BUCKET", "")
S3_REGION = os.environ.get("IVS_S3_REGION", "us-east-1")
S3_ENDPOINT_URL = os.environ.get("IVS_S3_ENDPOINT_URL") or None
S3_ACCESS_KEY = os.environ.get("IVS_S3_ACCESS_KEY", "")
S3_SECRET_KEY = os.environ.get("IVS_S3_SECRET_KEY", "")
S3_PREFIX = os.environ.get("IVS_S3_PREFIX", "ivs")
USE_S3 = bool(S3_BUCKET)

SMTP_HOST = os.environ.get("IVS_SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("IVS_SMTP_PORT", "587"))
SMTP_USER = os.environ.get("IVS_SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("IVS_SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("IVS_SMTP_FROM", "noreply@clipseek.local")
PUBLIC_APP_URL = os.environ.get("IVS_PUBLIC_APP_URL", "http://127.0.0.1:5173")

AUTH_RATE_LIMIT = int(os.environ.get("IVS_AUTH_RATE_LIMIT", "10"))
AUTH_RATE_WINDOW_SEC = int(os.environ.get("IVS_AUTH_RATE_WINDOW_SEC", "60"))

PERSON_QUERY_WORDS = {"man", "woman", "person", "people", "boy", "girl", "human", "pedestrian"}


def validate_production_config() -> None:
    if not IS_PRODUCTION:
        return
    problems: list[str] = []
    if not JWT_SECRET or JWT_SECRET == "dev-change-me-ivs-secret" or len(JWT_SECRET) < 32:
        problems.append("IVS_JWT_SECRET must be a strong secret (32+ chars)")
    if "localhost" in DATABASE_URL and os.environ.get("IVS_ALLOW_LOCAL_DB") != "1":
        problems.append("IVS_DATABASE_URL should point at production Postgres + pgvector")
    if not CORS_ORIGINS or "*" in CORS_ORIGINS:
        problems.append("IVS_CORS_ORIGINS must be an explicit frontend origin list")
    if problems:
        raise RuntimeError("Production config invalid: " + "; ".join(problems))


def ensure_storage_dirs() -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    THUMBS_DIR.mkdir(parents=True, exist_ok=True)
