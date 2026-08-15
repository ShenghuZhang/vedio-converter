
# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Video Library (视频库) — a **demand-driven transcoding** video streaming platform. Users upload videos; transcoding only happens when the user clicks play. Results are cached permanently for instant replay.

Three playback modes:
- **HLS 缓存** — on-demand HLS fMP4 transcoding, cached to disk, scrubbable
- **MP4 缓存** — on-demand MP4 (H.264/AAC + faststart) transcoding, cached to disk, HTTP Range seek
- **实时流** — real-time fMP4 stream via MSE, pure memory (no disk), remux if source is H.264/AAC

- **Backend:** Python 3.11 + FastAPI + FFmpeg (HLS fMP4/CMAF, MP4, realtime stream)
- **Frontend:** React 18 + TypeScript + Vite + hls.js + Tailwind CSS + MSE API
- **Deployment:** Docker Compose (backend + frontend with Nginx reverse proxy), named volumes for data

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

### Core Design: Demand-Driven Transcoding + Real-Time Stream

```
Upload:   save original → detect metadata → generate thumbnail → status: uploaded
HLS/MP4:  trigger transcode → encode → cache to disk → status: ready
Stream:   FFmpeg pipe → fMP4 → MSE in browser → pure memory, instant start
Cache:    transcoded output is permanent; subsequent plays are instant
```

Tasks are **not** auto-transcoded on upload. The first click-to-play triggers encoding.
Real-time stream mode needs no pre-transcode — starts immediately.

### Three Playback Modes

| Mode | Transcode | Storage | Seek | Latency | Best for |
|------|-----------|---------|------|---------|----------|
| HLS 缓存 | libx264 → fMP4 | Disk (hls/) | Instant (segment-level) | High (encode time) | Repeated watching |
| MP4 缓存 | libx264 → faststart MP4 | Disk (outputs/) | Fast (HTTP Range) | High (encode time) | Download + play |
| 实时流 | remux or realtime encode | None (memory) | FFmpeg -ss restart | Low (instant start) | Quick preview |

### Backend Structure (`backend/src/`)

- **`main.py`** — FastAPI app entry point, CORS config, router registration
- **`api/`** — Route layer:
  - `videos.py` — User-facing: upload, list, get, delete, cover, HLS file serving, MP4 serving, download
  - `transcode.py` — Transcode operations: start (hls/mp4), status poll, cancel
  - `stream.py` — Real-time streaming endpoint (fMP4 pipe, copy or reencode)
  - `schemas.py` — Pydantic models (HealthResponse, VideoResponse, TranscodeStatusResponse, etc.)
- **`core/`** — Business logic:
  - `task_manager.py` — `TaskManager` singleton. In-memory task dict, transcode worker thread queue, task lifecycle (UPLOADED → PREPARING → TRANSCODING → READY/ERROR).
  - `converter.py` — `VideoConverter` wraps FFmpeg via `subprocess`. Methods: `convert_to_hls()`, `convert_to_mp4()`, `stream_mp4_pipe()`. Tracks running processes for cancellation. Thread count is limited (CPU/2, min 2, max 4) to prevent OOM.
  - `detector.py` — `VideoDetector`: ffprobe metadata extraction + thumbnail frame extraction.

### Frontend Structure (`frontend/src/`)

- **`App.tsx`** — Root component with two-pane layout (left: video list, right: player). Manages video list state, health check, polling for active transcodes (1s interval when task is transcoding/preparing).
- **`components/`** — `VideoPlayer.tsx` (multi-mode player: hls.js for HLS, native `<video>` for MP4 cache, custom MSE pump for real-time stream), `VideoList.tsx`, `FileDropzone.tsx`, `ProgressBar.tsx`
- **`services/api.ts`** — API client wrapping fetch calls to `/api/*`
- **`types/index.ts`** — TypeScript type definitions matching backend schemas

### Real-Time Stream (MSE) Data Flow

1. User switches to 实时流 mode → `loadMseStream()` in VideoPlayer.tsx
2. Frontend fetches `GET /api/videos/{id}/stream?start=0`
3. Backend starts FFmpeg pipe: `-c copy` if source is H.264/AAC (instant), else realtime libx264 encode
4. FFmpeg outputs fragmented MP4 (fMP4) to stdout → `StreamingResponse`
5. Frontend reads stream via `ReadableStream`, appends to `SourceBuffer` in `sequence` mode
6. On seek: abort current fetch, `sourceBuffer.abort()` to reset, restart fetch with new `?start=`
7. First chunk appended → auto `video.play()` (catches autoplay block silently)

### HLS Output Format

Output is **fMP4 (CMAF)** format in `hls/{task_id}/`:
- `playlist.m3u8` — HLS v7 playlist
- `init.mp4` — initialization segment (codec header)
- `segment_000.m4s`, `segment_001.m4s`, … — ~10s media segments

### Docker Compose Layout

- **backend** service: `backend/Dockerfile` (python:3.11-slim + FFmpeg installed via apt).
  - Uses **named volumes** for data: `uploads`, `outputs`, `hls` (not bind mounts — avoids permission issues on macOS)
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
| GET | `/videos/{id}/mp4?start=N` | Serve cached MP4 (start param for FFmpeg -ss stream) |
| GET | `/videos/{id}/stream?start=N` | **Real-time fMP4 stream** (memory-only pipe) |
| GET | `/videos/{id}/download` | Download original file |
| POST | `/transcode/{id}/start` | Trigger transcode (`output_format: hls \| mp4`) |
| GET | `/transcode/{id}/status` | Poll transcode progress |
| POST | `/transcode/{id}/cancel` | Cancel running transcode |

## Important Notes

- **No database.** All task state is in-memory in `TaskManager`. Backend restart = lost task records (files in volumes persist).
- **Task ID = UUID.** Files are stored as `{task_id}_{filename}` in uploads/, and `{task_id}/` subdirectory in hls/.
- **Cover image** is extracted at 10% of video duration (clamped 1–30s) as a JPEG.
- **Path traversal protection** on HLS file serving endpoint — always resolve paths and verify they're within the task's hls directory.
- **CORS is fully open** (`allow_origins=["*"]`) in the backend — fine for Docker/local dev but should be restricted in production.
- **Docker image builds** use Tsinghua mirrors (apt + pip) for faster builds in China.
- **FFmpeg thread limit** (`TRANSCODE_THREADS` in converter.py): CPU count / 2, clamped to 2–4 threads. Prevents OOM kills with high-res or unusual codecs (e.g., tscc).
- **MP4 cached mode** uses native `<video>` with `currentTime` seek (relies on HTTP Range), not `?start=` FFmpeg streaming — because stdout stream can't have faststart moov at head.
- **MSE seek** uses `sourceBuffer.abort()` (not remove+add SourceBuffer) and guards against rapid re-entry with `isSeeking` flag.
