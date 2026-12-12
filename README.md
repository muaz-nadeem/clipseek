# Clipseek

**Find the moment, not the filename.**

Clipseek lets you upload a video (it is tuned for fixed CCTV cameras, but any footage works) and ask questions about it: **“when did a white car arrive?”**, **“how many people walked by after 2:00?”**, **“a person carrying a backpack”**. It answers in a sentence and returns only the matching moments, each playable on its own or back to back.

Built with **React, TypeScript, FastAPI, PostgreSQL, YOLOv8, ByteTrack, and CLIP**. The project combines a full-stack user workflow with a background computer-vision pipeline, semantic retrieval, and on-demand video export.

## What it delivers

- **Questions, not just keywords:** “when…”, “how many…”, “is there…”, plus time filters (“after 1:30”, “between 2 and 5 min”, “in the last 10 minutes”). The answer is a sentence plus the matching moments.
- **Only the relevant parts:** each result is the time span the matched object was on screen (from tracking), merged when matches overlap. A timeline shows every match; one click plays just that span, or “Play all” plays them back to back.
- **Fast CCTV indexing:** a motion gate skips idle footage; YOLO runs on OpenVINO on Intel CPUs. On a 4-core laptop CPU, a 4m50s camera clip with ~50 s of activity indexes in about 17–25 s.
- **Any format:** MP4, MOV, AVI, MKV, WebM, TS, raw `.h264/.h265` DVR exports, up to 4 GB / 3 h. Formats a browser can't play get an H.264 copy automatically.
- **Edge cases handled:** non-video or truncated files are rejected at upload, variable frame rates and wrong frame-rate headers, burned-in clocks and flicker, night/IR (black-and-white) footage, tiny objects, and deleting a video while it indexes (indexing is cancelled).
- **Account-scoped libraries:** registration, login, refresh tokens, password reset; media URLs use short-lived per-video tokens.

## Performance experiment

An initial developer-run comparison used the same sample video, approximately **5 sampled frames/second**, and **CLIP batches of 8**:

| Environment | Measured pipeline time |
| --- | ---: |
| Local machine, one baseline run | 96.226 s |
| Colab GPU, run 1 | 22.895 s |
| Colab GPU, run 2 | 22.558 s |
| Colab GPU, run 3 | 21.037 s |
| **Colab GPU median** | **22.558 s** |

The remote median was **4.27× faster**, a **76.6% reduction** relative to the local baseline. The local run computed 803 image embeddings and selected 355 entries for storage.

**Scope:** these are reported development measurements, not a controlled hardware study or production latency guarantee. The benchmark includes decoding, detection, tracking, image preparation, embedding, and filtering; it mocks database operations and excludes upload, queue wait, explicit model warmup, and clip export. Exact hardware and dependency versions were not captured with these results, and remote embedding counts were not recorded here. A reproducible comparison should record these details and evaluate output quality as well as time.

## Architecture

```mermaid
flowchart TD
    A[React upload] --> B[FastAPI validates and saves video]
    B --> C[Video record and queued job]
    C --> D[Worker samples frames with OpenCV]
    D --> E[YOLO detects objects]
    E --> F[ByteTrack assigns track IDs]
    F --> G[Crop objects and skip repeated appearances]
    D --> H[Periodic whole-frame images]
    G --> I[Batch CLIP image embeddings]
    H --> I
    I --> J[Filter similar embeddings]
    J --> K[(PostgreSQL visual index)]
    L[Text query] --> M[CLIP text embedding]
    M --> N[Similarity search and result filtering]
    K --> N
    N --> O[Timestamped matches]
    O --> P[FFmpeg exports or reuses cached clip]
    B --> P
    P --> Q[Browser playback]
```

### Index once, ask repeatedly

1. **Upload:** validate type, size and that the file really contains a decodable video stream; save the original; queue indexing.
2. **Decode:** FFmpeg decodes, samples (default 4 fps, using real timestamps) and downsizes frames in its own process.
3. **Motion gate:** background subtraction on a 320 px grayscale copy (~1 ms/frame). YOLO only runs on frames with motion, for 1 s after motion stops, and on a keyframe every 10 s so parked or stationary objects are still indexed. Pixels that are “always moving” (clock overlays, leaves, flicker) are ignored; sudden global changes (IR switching, lights) refresh the scene view.
4. **Detect and track:** YOLOv8n (OpenVINO on CPU, CUDA when available) and ByteTrack. Each track's on-screen span is stored.
5. **Embed:** padded object crops and whole frames are letterboxed to a square (so CLIP sees the whole person or scene), deduplicated with cheap hashes, then embedded in batches by CLIP ViT-B/32. A second gate drops near-identical vectors.
6. **Ask:** the question is parsed into a visual description, an intent (find / when / count / yes-no), object classes and a time range. CLIP scores every vector of the video in NumPy (milliseconds). A match is kept only if it prefers the query over background descriptions *and* over the bare object class (“a person” for “a person in a red jacket”), which rejects best-of-a-bad-lot results. Matches become moments from the track spans.
7. **Play:** the player streams the original (range requests) and plays only the moment; thumbnails show the matched box. Unplayable formats use the generated H.264 copy, or an on-demand WebM clip as a last resort.

### Engineering choices

| Choice | Reason and tradeoff |
| --- | --- |
| Motion-gated detection | Idle CCTV costs almost nothing; a moving camera simply detects every sampled frame. Very slow movers below the motion threshold are caught by 10 s keyframes. |
| FFmpeg decode pipe | Decoding, frame dropping and scaling run outside Python; timestamps stay correct for variable-frame-rate exports. |
| OpenVINO YOLO on CPU | ~2× faster than PyTorch on Intel CPUs; exported once automatically. CLIP stays on PyTorch (OpenVINO was not faster for it here). |
| Track spans as results | Results cover the whole appearance instead of a fixed ±5 s window; long tracks (e.g. a parked car) are trimmed to the matching observations. |
| Contrastive relevance filter | Fewer false positives and real “no” answers; some weak true matches can be rejected (tune `IVS_SEARCH_MIN_RELEVANCE`). |
| In-memory NumPy scoring | No pgvector dependency for search; per-video matrices are cached and invalidated on re-index. |

## Local setup

### Prerequisites

- Python 3.11+; CI uses Python 3.12.
- Node.js 22.12+ and npm.
- PostgreSQL with a database your configured user can initialize.
- Internet access for the first model download.
- Optional: an NVIDIA GPU and compatible CUDA-enabled PyTorch installation.

Redis and pgvector are optional locally. FFmpeg uses the system installation or the `imageio-ffmpeg` bundled binary.

### 1. Install the backend

```sh
git clone https://github.com/muaz-nadeem/clipseek.git
cd clipseek/backend
python -m venv .venv
```

Activate the environment:

```powershell
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
```

```sh
# macOS / Linux
source .venv/bin/activate
```

```sh
python -m pip install -r requirements-dev.txt
```

Copy `backend/.env.example` to `backend/.env`. Configure your own PostgreSQL connection and generate a signing secret:

```sh
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Example settings (replace the placeholders):

```dotenv
IVS_ENV=development
IVS_DATABASE_URL=postgresql://YOUR_USER:YOUR_PASSWORD@localhost:5432/intelligent_video_search
IVS_JWT_SECRET=YOUR_GENERATED_SECRET
IVS_CORS_ORIGINS=http://127.0.0.1:5173,http://localhost:5173
```

Create the database using your PostgreSQL administrator account, for example:

```sh
createdb -U postgres intelligent_video_search
```

The API initializes tables on startup. If pgvector is unavailable, it uses the array schema unless `IVS_REQUIRE_PGVECTOR=1` is set.

### 2. Download models

Run from `backend/` with the environment active:

```sh
python -c "from pathlib import Path; from ultralytics import YOLO; Path('models').mkdir(exist_ok=True); YOLO('yolov8n.pt').save('models/yolov8n.pt')"
python -c "from transformers import CLIPModel, CLIPProcessor; name='openai/clip-vit-base-patch32'; CLIPModel.from_pretrained(name); CLIPProcessor.from_pretrained(name)"
```

YOLO reads `backend/models/yolov8n.pt`; CLIP uses the Hugging Face model cache. Downloading weights does not require a paid inference API.

### 3. Start the API

```sh
python -m uvicorn app.main:app --reload --port 8001
```

Development docs: [localhost:8001/docs](http://127.0.0.1:8001/docs). Health: [localhost:8001/health](http://127.0.0.1:8001/health).

Without Redis, indexing uses a local background thread. If Redis is reachable, start the RQ worker too; otherwise jobs wait in its queue. The standard RQ worker is intended for Linux/WSL:

```sh
python -m app.workers.worker
```

### 4. Start the frontend

In another terminal, from the repository root:

```sh
cd frontend
npm ci
```

Copy `frontend/.env.example` to `frontend/.env`, then:

```sh
npm run dev
```

Open [localhost:5173](http://127.0.0.1:5173), create an account, upload a video, wait for indexing, and enter a visual description. Authentication is enabled by default.

## Key configuration

Defaults live in [`backend/app/config.py`](backend/app/config.py). Restart the API/worker after changing settings; re-index videos after changing capture settings.

| Variable | Default | Purpose |
| --- | --- | --- |
| `IVS_INDEX_TARGET_FPS` | `4` | Frames per second decoded for analysis |
| `IVS_INDEX_MAX_WIDTH` | `1280` | Frames are downscaled to at most this width |
| `IVS_MOTION_GATING` | `1` | Skip detection on frames without motion |
| `IVS_MOTION_MIN_AREA` | `0.0015` | Smallest moving blob (fraction of frame) that counts as activity |
| `IVS_KEYFRAME_INTERVAL_SEC` | `10` | Detect at least this often even without motion |
| `IVS_YOLO_BACKEND` | `auto` | `auto` uses OpenVINO on CPU when installed; `torch` forces PyTorch |
| `IVS_YOLO_IMGSZ` / `IVS_YOLO_CONF` | `640` / `0.3` | Detector input size and confidence |
| `IVS_CLIP_BATCH_SIZE` | `16` | Images per CLIP call |
| `IVS_MIN_CROP_PX` | `20` | Smaller objects are tracked but not embedded |
| `IVS_SCENE_INTERVAL_SEC` | `3` | Whole-frame check interval; `0` disables it |
| `IVS_SEARCH_MIN_RELEVANCE` | `0.55` | How strongly a match must prefer the query over background/class descriptions |
| `IVS_SEARCH_MIN_SCORE` / `IVS_SEARCH_SCORE_MARGIN` | `0.20` / `0.05` | Raw CLIP floor and maximum drop below the best match |
| `IVS_CLIP_PADDING_SEC` | `1.5` | Context added on each side of a moment |
| `IVS_MAX_UPLOAD_BYTES` / `IVS_MAX_DURATION_SEC` | 4 GiB / 3 h | Upload limits |

## Validation and benchmarking

From `backend/`:

```sh
python -m pytest tests -q
```

From `frontend/`:

```sh
npm test
npm run build
npm run lint
```

Tests cover auth helpers, upload limits, sampling, appearance gates, relevance filtering, indexing failures, worker initialization/recovery, storage paths, and clip export. GitHub Actions runs a lightweight backend subset: ML-dependent tests skip when their dependencies are absent. Install the full development requirements to exercise additional tests.

For a real upload → indexing → search → clip-decoding check, put your own test video at `backend/samples/traffic-video.mp4` and run from `backend/`:

```sh
python -m scripts.smoke_test
```

Requires cached models and PostgreSQL permissions to create a temporary schema. The smoke test checks authentication and cross-account access, uses isolated media/schema, and cleans up. It covers local-thread and array-storage paths, not Redis, S3, or browser playback.

For inference benchmarking without database writes:

```sh
python -m scripts.benchmark_indexing samples/traffic-video.mp4 --output benchmark.json
python -m scripts.benchmark_indexing samples/traffic-video.mp4 --no-motion-gating   # baseline
```

Run the same video/settings three times per environment and compare medians. Record hardware, package versions, video properties, embedded/stored counts, and retrieval quality. Test CLIP batches 8, 16, and 32 independently of FPS changes. Check CUDA with:

```sh
python -c "import torch; print('CUDA:', torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')"
```

## Deployment boundaries

The included [`backend/Dockerfile`](backend/Dockerfile) is a **CPU backend image**, not the GPU benchmark environment:

```sh
docker build -t clipseek-api ./backend
```

Provide `IVS_ENV=production`, a strong `IVS_JWT_SECRET`, `IVS_DATABASE_URL`, explicit `IVS_CORS_ORIGINS`, and `IVS_PUBLIC_APP_URL` at runtime. Make model weights/cache available, set `IVS_YOLO_MODEL` if needed, and persist `/data/storage` or configure S3-compatible storage. The image serves port 8000.

A separate remote GPU worker needs a shared queue, database, accessible video storage, and a CUDA-compatible runtime. A laptop-local video path is inaccessible to a remote worker. Hugging Face hosting and a dedicated remote indexing API have not been deployed or validated in this repository.

The frontend builds to `frontend/dist`; configure the host for SPA route fallback. Set `VITE_API_URL` before building. Configure SMTP for production password-reset email delivery.

## Repository map

```text
backend/
  app/api/          Auth, upload, library, search, clips, health
  app/ml/           Detector, tracker, encoders, appearance gates
  app/services/     Indexing, retrieval, clip export, storage
  app/database/     PostgreSQL schemas and queries
  app/workers/      Queue, RQ worker, interrupted-job recovery
  scripts/          Benchmark, smoke test, migration, experiments
  tests/            Backend regression tests
frontend/
  src/app/          Routing and app composition
  src/features/     Auth, library, search, marketing, legal
  src/shared/       API client and shared components
.github/workflows/  Automated checks
```

## Limitations and next steps

- CLIP matches what things *look like*. It cannot judge actions or motion well (“running” vs “standing”), negation (“without a bag”), audio, text or licence plates.
- Counts come from object tracking: occlusions can split or merge people, so treat counts as estimates.
- Colour questions are unreliable on night/IR footage; the answer says so.
- Very small or distant objects (below `IVS_MIN_CROP_PX`) are tracked but not described.
- Similarity scores are not probabilities; every answer links to the clip so it can be verified.

## Credits

Built by [Muaz Nadeem](https://github.com/muaz-nadeem). Uses Ultralytics YOLO/ByteTrack, OpenAI CLIP via Transformers, and FFmpeg. Third-party code, models, and media retain their respective licenses. The landing-page preview is illustrative; photo attribution is in [`frontend/public/image-credits.txt`](frontend/public/image-credits.txt).
