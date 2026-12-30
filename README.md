# Audio Memory Map 
![Status](https://img.shields.io/badge/status-active-brightgreen)
![Stage](https://img.shields.io/badge/stage-full--stack%20prototype-orange)
![Architecture](https://img.shields.io/badge/architecture-Streamlit%20%E2%86%92%20FastAPI-blue)
![Feature](https://img.shields.io/badge/feature-interactive%20audio%20map-teal)
![Data](https://img.shields.io/badge/data-transcripts%20%2B%20coordinates-green)
![Storage](https://img.shields.io/badge/storage-unified%20engine-purple)
![Mode](https://img.shields.io/badge/mode-local%20or%20cloud-yellow)
![Infra](https://img.shields.io/badge/infra-S3%20%2B%20pgvector-0ea5e9)

A spatial audio mapping application that allows users to record or upload voice memories, attach them to geographic coordinates, transcribe them, and visualize them on an interactive map.

This application is built using a **Streamlit** frontend and a **FastAPI** backend, featuring a unified, modular storage engine that supports local development and transitions seamlessly to cloud deployment (AWS S3 & PostgreSQL/pgvector).

---

## Architecture Overview

```
Streamlit UI (Port 8501)
     ↓ (HTTP requests)
FastAPI Backend (Port 8000)
     ↓ (Unified Storage Engine)
┌─────────────────────────────────┐
│           Storage Layer         │
├────────────────┬────────────────┤
│  Local Mode    │  Cloud Mode    │
│  - JSON DB     │  - PostgreSQL  │
│  - Local Disk  │  - AWS S3      │
└────────────────┴────────────────┘
```

---

## Phase 0 exit criteria

Tracking progress against the [Phase 0 epic](https://github.com/rebeccachery/audio-memory-map/issues/1) (evolving this from a personal voice-memory prototype into a disaster-signal community network):

- [x] `POST /signals` with audio returns an auto-transcript (P0-7/P0-8, via local Whisper or the OpenAI API — see "Speech-to-text" below). **Caveat:** Whisper's support for Haitian Creole (`ht`), the pilot region's own `default_language`, is weak — `language_detected` may be wrong or absent for exactly the population this tool targets. Flagging as a known gap, not silently claiming full coverage.
- [x] `GET /signals?region_id=` and bbox filters work
- [x] `POST /sync/batch` is idempotent on `(client_id, local_id)`
- [x] Write endpoints require a region token; reads stay public
- [x] `pytest tests/` passes

---

## Project Structure

```
├── backend/
│   ├── main.py             # FastAPI application and route definitions
│   ├── models/             # Pydantic schemas (signals, regions)
│   ├── services/stt.py     # Speech-to-text (local Whisper or OpenAI API)
│   ├── db/                 # SQL migrations and migrate runner
│   └── storage.py          # Unified Local/Cloud Storage controller
├── docker-compose.yml      # Local Postgres + PostGIS for cloud dev
├── Makefile                # db-up, migrate, and smoke-test helpers
├── frontend/
│   └── streamlit_app.py    # Streamlit dashboard and interactive folium map
├── data/                   # Local database directory (JSON)
├── uploads/                # Local raw audio uploads folder
├── .env.example            # Environment configurations template
├── .env                    # Active configurations (ignored by git)
├── requirements.txt        # Project dependencies
└── README.md               # Project documentation
```

---

## Quick Start

### 1. Prerequisites
Use **Python 3.10+** (3.12 recommended). Streamlit does not support Python **3.9.7** specifically — if `pip install` fails with “No matching distribution found for streamlit”, recreate the venv with a newer Python (e.g. `python3.12 -m venv venv`).

### 2. Setup Dependencies
Create a virtual environment and install the required libraries:
```bash
python3.12 -m venv venv   # or another 3.10+ interpreter; avoid 3.9.7
source venv/bin/activate  # On Windows use `venv\Scripts\activate`
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Install is much faster when `pip` is up to date (older pip may try to compile `pyarrow` from source). The main app only needs Streamlit and FastAPI — `gradio` is optional for legacy prototypes in `requirements-legacy.txt`.

### 3. Environment Configurations
Configure your storage choices. Copy the example configuration template:
```bash
cp .env.example .env
```
By default, the application runs in `LOCAL` mode, using local files and JSON directories. 

To use cloud storage, set `STORAGE_TYPE=CLOUD` in your `.env` and fill out your **AWS S3** and **PostgreSQL** credentials.

### Speech-to-text

`POST /signals` and `POST /sync/batch` auto-transcribe audio whenever no manual `transcript` is supplied. Three providers, chosen via `STT_PROVIDER` in `.env`:

- **`local`** (default) — [faster-whisper](https://github.com/SYSTRAN/faster-whisper), runs fully offline. Install with `pip install faster-whisper` (or uncomment it in `requirements.txt`), and install **ffmpeg** as a system dependency (`brew install ffmpeg` on macOS, `apt-get install ffmpeg` on Debian/Ubuntu) — it's needed to decode non-WAV formats like mp3/webm. The model set by `WHISPER_MODEL` (default `base`, ~140MB) downloads and caches on first use — the first transcription after a fresh install will be noticeably slower than every one after it.
- **`openai`** — calls the OpenAI API with `OPENAI_API_KEY`. No local model or ffmpeg needed, but requires network connectivity, which is often exactly what's unavailable in a disaster-response field deployment. Install with `pip install openai`.
- **`polyflow`** — calls a [polyflow-eval](https://github.com/rebeccachery/polyflow-eval)-scorable ASR service (polyflow-inference) at `POLYFLOW_ASR_URL`. The service's `model_version` is stored with each signal, so you can look up how accurate that model is. Placeholder output from the service's stub backend is treated as a failure.

If the configured provider's dependency isn't installed, or transcription fails for any reason, signal creation still succeeds — it just gets an empty transcript instead of a 500. The reason is written to the server log.

**Language.** The region's `default_language` is passed to local Whisper, so set it to the language people will speak (`ht` for Haitian Creole). It defaults to `en`; use `auto` to let the model detect the language. `language_detected` is only filled in when the model did the detecting.

**Status.** Every signal says where its transcript came from in `transcript_status`, and which model wrote it in `transcript_model`:

| `transcript_status` | Meaning |
|---|---|
| `provided` | Typed by a person; never overwritten |
| `transcribed` | Written by speech-to-text |
| `no_speech` | Speech-to-text ran and found no words |
| `failed` | Speech-to-text didn't run; retry with `POST /signals/{id}/transcribe` |
| `null` | Stored before this field existed |

### Cloud mode local dev

Run PostgreSQL with PostGIS locally via Docker before using `STORAGE_TYPE=CLOUD`:

```bash
# Start Postgres + PostGIS
make db-up

# Wait until ready, then apply SQL migrations
make migrate
```

This uses the `postgis/postgis:15-3.4` image defined in `docker-compose.yml` and applies files from `backend/db/migrations/` in order. Set in your `.env`:

```bash
STORAGE_TYPE=CLOUD
POSTGRES_URL=postgresql://postgres:postgres@127.0.0.1:5432/disaster_signals
```

Useful commands:

| Command | Purpose |
|---------|---------|
| `make db-up` | Start the database container |
| `make db-down` | Stop containers |
| `make db-logs` | Tail database logs |
| `make db-ready` | Check Postgres health |
| `make migrate` | Apply pending SQL migrations (`python -m backend.db`) |
| `make db-smoke` | Start DB, migrate, verify PostGIS |

Migration tracking uses a `schema_migrations` table so each `.sql` file runs once.

Install dev dependencies before migrating:

```bash
make setup-dev
# or: ./venv/bin/pip install -r requirements-dev.txt
```

Current migrations:

| File | Purpose |
|------|---------|
| `001_init_postgis.sql` | Enable `uuid-ossp` and PostGIS extensions |
| `002_signals_and_regions.sql` | Create `regions` and `signals` tables with indexes |
| `003_transcript_status.sql` | Add `transcript_status` and `transcript_model` to `signals` |

Run migrations before using `STORAGE_TYPE=CLOUD` with the new signal schema. There is no `memories` table in this schema — legacy `/memories` writes always persist to local JSON, even in `STORAGE_TYPE=CLOUD` (see the `Memories (deprecated)` section above).

### Running tests

```bash
make setup-dev  # installs pytest, httpx, psycopg2-binary
PYTHONPATH=. pytest tests/
```

The suite runs entirely against `STORAGE_TYPE=LOCAL` with an isolated temp directory (see `tests/conftest.py`) — it never touches the real `data/` or `uploads/` directories. A handful of DB-schema tests (marked `integration`) are skipped unless `RUN_DB_INTEGRATION=1` is set with `make db-up` running:

```bash
make db-up
RUN_DB_INTEGRATION=1 POSTGRES_URL=postgresql://postgres:postgres@127.0.0.1:5432/disaster_signals PYTHONPATH=. pytest tests/
```

### 4. Running the App

Run the FastAPI backend:
```bash
uvicorn backend.main:app --reload --port 8000
```

In a separate terminal window, start the Streamlit frontend:
```bash
PYTHONPATH=. streamlit run frontend/streamlit_app.py
```

Open your browser to [http://localhost:8501](http://localhost:8501) to explore your Audio Memory Map.

### 5. Try the signals API end-to-end

With the backend running and `ADMIN_API_KEY` set in `.env`, the fastest way to get a region + write token is:

```bash
make seed-region
# Created region: Pilot Region (7c9e6679-7425-40de-944b-e07fc1f90ae7)
# Write token (shown once — save it now): AbCdEf...
```

Paste that `region_id` and `write_token` into your `.env` as `REGION_ID`/`REGION_WRITE_TOKEN` and the Streamlit sidebar's "Report Signal" form will work too — until then it shows a setup warning instead of silently failing.

Or create a region over the API yourself:

```bash
curl -s -X POST http://localhost:8000/regions \
  -H "X-Admin-Key: $ADMIN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name": "Pilot Region", "min_lat": 18.4, "max_lat": 18.6, "min_lon": -72.4, "max_lon": -72.2, "default_language": "ht"}'
# => {"region": {"id": "<region_id>", ...}, "write_token": "<write_token>"}
```

Either way, use the resulting `region_id` and `write_token` to create a signal:

```bash
curl -s -X POST http://localhost:8000/signals \
  -H "X-Region-Token: <write_token>" \
  -F "region_id=<region_id>" \
  -F "type=need" \
  -F "urgency=critical" \
  -F "lat=18.5" \
  -F "lon=-72.3" \
  -F "transcript=Need clean water near the market" \
  -F "audio=@tests/fixtures/sample.wav"
# => 201 Created, the full signal object (id, status, transcript_original, ...)
```

Then list what's in the region:

```bash
curl -s "http://localhost:8000/signals?region_id=<region_id>"
```

`GET` endpoints never need a token; only the `POST` above does.

Drop the `-F "transcript=..."` line and swap in `tests/fixtures/sample_speech.wav` (a real short recording, unlike `sample.wav`'s test tone) to see auto-transcription fill in `transcript_original`/`language_detected`/`audio_duration_s` instead.

---

## API Endpoints

- **`GET /health`**: Health check.

### Signals (current)

- **`POST /signals`**: Uploads a new signal (multipart form: `region_id`, `type`, `lat`, `lon`, plus optional `urgency`, `accuracy_m`, `title`, `transcript`, `client_id`, `local_id`, `captured_at`, `captured_offline`, `categories` (comma-separated), and the binary `audio` file). Requires an `X-Region-Token` header matching `region_id`'s write token. Returns 201 + the full signal. Sending the same `client_id` + `local_id` again returns 200 + the signal already stored, so clients can retry safely; reusing the pair in a different region returns 409.
- **`GET /signals`**: Lists signals — public, no auth. Query params: `region_id`, `since`, `type`, `urgency`, `status`, `min_lat`/`max_lat`/`min_lon`/`max_lon` (viewport bbox, all four or none), `limit`, `offset`.
- **`GET /signals/{id}`**: Fetch a single signal — public.
- **`GET /signals/{id}/audio`**: Streams the raw audio file for a signal — public.
- **`POST /signals/{id}/transcribe`**: Runs speech-to-text again on the stored audio, after a failure or to use a better model. Requires `X-Region-Token`. Returns 409 if a person typed the transcript, and 502 (keeping the existing transcript) if it fails again.

### Sync

- **`POST /sync/batch`**: Uploads multiple signals from one offline client in a single request. Multipart form: `region_id`, `client_id`, `items` (a JSON array of signal fields, each with a `local_id`), plus one audio file per item named `audio_{local_id}`. Requires `X-Region-Token`, same as `POST /signals`. Duplicate `(client_id, local_id)` pairs return the existing signal instead of erroring. Returns `{ results: [{ local_id, status: created|duplicate|error, signal_id, error }] }` — one result per item, so one bad item never fails the whole batch. Max batch size defaults to 20 (override with `SYNC_BATCH_MAX`).

### Regions

- **`POST /regions`**: Creates a region. Requires an `X-Admin-Key` header matching `ADMIN_API_KEY`. Returns `{ region, write_token }` — the write token is only ever shown here.
- **`GET /regions`**: Public list of regions (never includes the write-token hash).
- **`GET /regions/{id}`**: Fetch a single region.

Seed a pilot region for local development with `make seed-region` (works against LOCAL or CLOUD storage, per `STORAGE_TYPE`); it prints the region's write token once.

### Memories (deprecated)

- **`GET /memories`**, **`POST /memories`**, **`GET /memories/{audio_ref}/audio`**: The original prototype endpoints. Still functional, but responses now carry a `Deprecation: true` header — use `/signals` instead. In `STORAGE_TYPE=CLOUD`, these always persist to local JSON (there is no `memories` table in the current schema).

If you have existing entries in `data/memories.json` from before the signals API existed, migrate them once with:

```bash
make seed-region  # if you don't already have a region
PYTHONPATH=. ./venv/bin/python -m backend.scripts.migrate_memories_to_signals --region-id <region_id>
```

Safe to re-run — already-migrated records (matched by their original id) are skipped. The original file is backed up to `data/memories.json.bak` on first run, and existing files in `uploads/` are untouched (both memories and signals reference audio by the same filename).
