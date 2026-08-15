
# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Video Library (视频库) — a **demand-driven transcoding** video streaming platform. Users upload videos; transcoding to HLS fMP4 only happens when the user clicks play. Results are cached permanently for instant replay.

- **Backend:** Python 3.11 + FastAPI + FFmpeg (HLS fMP4/CMAF)
- **Frontend:** React 18 + TypeScript + Vite + hls.js + Tailwind CSS
- **Deployment:** Docker Compose (backend + frontend with Nginx reverse proxy)

## Common Commands

### Docker (recommended)

```bash
# Build and start all services
docker-compose up -d --build

# View logs (all or specific service)
docker-compose logs -f
docker-compose logs -f backend
docker-compose logs -f frontend

# Stop services
docker-compose down

# Stop and remove volumes (deletes all uploaded/transcoded data)
docker-compose down -v
```

After starting, the app is at **http://localhost:8099** (frontend, Nginx-served), backend API at **http://localhost:8000**.

### Local Development

**Backend:**
```bash
cd backend
pip install -r requirements.txt
python -m uvicorn src.main:app --reload --host 0.0.0.0 --port 8000
```
API docs: http://localhost:8000/docs

**Frontend:**
```bash
cd frontend
npm install
npm run dev          # starts Vite dev server on port 5173, proxies /api to :8000
npm run build        # production build to dist/
npm run preview      # preview production build
```

### Prerequisites

- FFmpeg and FFprobe must be installed on the host for local development
  (the Docker image already includes them)
- Python 3.9+
- Node.js 16+

## Architecture

### Core Design: Demand-Driven Transcoding

```
Upload:  save original → detect metadata → generate thumbnail → status: uploaded
Play:    trigger transcode → HLS fMP4 segmentation → status: ready
Cache:   transcoded output is permanent; subsequent plays are instant
```

Tasks are **not** auto-transcoded on upload. The first click-to-play triggers FFmpeg HLS encoding.

### Backend Structure (`backend/src/`)

- **`main.py`** — FastAPI app entry point, CORS config, router registration
- **`api/`** — Route layer, split into two concerns:
  - `videos.py` — User-facing: upload, list, get, delete, cover, HLS file serving, download
  - `transcode.py` — Transcode operations: start, status poll, cancel
  - `schemas.py` — Pydantic models (HealthResponse, VideoResponse, TranscodeStatusResponse, etc.)
- **`core/`** — Business logic:
  - `task_manager.py` — `TaskManager` singleton (global via `get_task_manager()`). In-memory task dict, HLS transcode worker thread queue, task lifecycle (UPLOADED → PREPARING → TRANSCODING → READY/ERROR). Task data is **in-memory only** — no database; restarting the backend loses task records (though files on disk persist).
  - `converter.py` — `VideoConverter` wraps FFmpeg via `subprocess`. Key method: `convert_to_hls()` producing fMP4 (CMAF) segments (~10s each). Tracks running processes for cancellation support.
  - `detector.py` — `VideoDetector`: ffprobe metadata extraction + thumbnail frame extraction.

### Frontend Structure (`frontend/src/`)

- **`App.tsx`** — Root component with two-pane layout (left: video list, right: player). Manages video list state, health check, polling for active transcodes (1s interval when any task is transcoding/preparing).
- **`components/`** — `VideoPlayer.tsx` (hls.js player), `VideoList.tsx`, `FileDropzone.tsx`, `ProgressBar.tsx`
- **`services/api.ts`** — API client wrapping fetch calls to `/api/*`
- **`types/index.ts`** — TypeScript type definitions matching backend schemas

### Data Flow on Play

1. User clicks a video in `VideoList` → `handleSelectVideo()` in App.tsx
2. If `hls_ready` is false → calls `api.startTranscode(video.id)` (`POST /api/transcode/{id}/start`)
3. Backend `TaskManager.start_hls_transcode()` adds task to queue, starts worker thread
4. Worker calls `VideoConverter.convert_to_hls()` → FFmpeg generates fMP4 HLS segments
5. Frontend polls via `fetchVideos()` every 1s when any task is active
6. Once `hls_ready = true`, `VideoPlayer` loads `hls_url` via hls.js
7. HLS files are served by `GET /api/videos/{id}/hls/{filename:path}` (static file serving with path-traversal protection)

### HLS Output Format

Output is **fMP4 (CMAF)** format in `backend/hls/{task_id}/`:
- `playlist.m3u8` — HLS v7 playlist
- `init.mp4` — initialization segment (codec header)
- `segment_000.m4s`, `segment_001.m4s`, … — ~10s media segments

### Docker Compose Layout

- **backend** service: `backend/Dockerfile` (python:3.11-slim + FFmpeg installed via apt). Volumes: `uploads/`, `outputs/`, `hls/` mounted from host for persistence.
- **frontend** service: `frontend/Dockerfile` — multi-stage build (Node build → Nginx serve). Nginx config (`frontend/nginx.conf`) proxies `/api` to the backend service, serves static files, sets 2GB upload limit, 300s timeout.

## Key API Endpoints (prefix: `/api`)

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/health` | Health check (FFmpeg availability) |
| POST | `/videos` | Upload a video file |
| GET | `/videos` | List all videos |
| GET | `/videos/{id}` | Get video details |
| DELETE | `/videos/{id}` | Delete video + all files |
| GET | `/videos/{id}/cover` | Serve cover image |
| GET | `/videos/{id}/hls/{filename}` | Serve HLS files (m3u8, m4s, init.mp4) |
| GET | `/videos/{id}/download` | Download original file |
| POST | `/transcode/{id}/start` | Trigger HLS transcode (on-demand) |
| GET | `/transcode/{id}/status` | Poll transcode progress |
| POST | `/transcode/{id}/cancel` | Cancel running transcode |

## Important Notes

- **No database.** All task state is in-memory in `TaskManager`. Backend restart = lost task records (files remain on disk).
- **Task ID = UUID.** Files are stored as `{task_id}_{filename}` in uploads/, and `{task_id}/` subdirectory in hls/.
- **Cover image** is extracted at 10% of video duration (clamped 1–30s) as a JPEG.
- **Path traversal protection** on HLS file serving endpoint — always resolve paths and verify they're within the task's hls directory.
- **CORS is fully open** (`allow_origins=["*"]`) in the backend — fine for Docker/local dev but should be restricted in production.
- **Docker image builds** use Tsinghua mirrors (apt + pip) for faster builds in China.
