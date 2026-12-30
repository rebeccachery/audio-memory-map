#!/usr/bin/env bash
# Creates GitHub issues for Phase 0: Disaster Signal Backend Foundation.
# Safe to re-run: skips issues that already exist (matched by title prefix).
# Prerequisites: gh auth login
set -euo pipefail

REPO="${GITHUB_REPO:-rebeccachery/audio-memory-map}"
LABEL="phase-0"
EPIC_URL="${EPIC_URL:-https://github.com/${REPO}/issues/1}"

ensure_label() {
  gh label create "$LABEL" --repo "$REPO" --color "0E8A16" --description "Phase 0: disaster signal backend foundation" 2>/dev/null || true
}

issue_exists() {
  local title="$1"
  gh issue list --repo "$REPO" --state all --search "in:title \"${title}\"" --json title --jq '.[].title' | grep -Fxq "$title"
}

create_issue() {
  local title="$1"
  local body="$2"
  if issue_exists "$title"; then
    echo "Skip (exists): $title"
    return 0
  fi
  gh issue create --repo "$REPO" --title "$title" --label "$LABEL" --body "$body"
  echo "Created: $title"
}

ensure_label

create_issue "[Epic] Phase 0 — Disaster Signal Backend Foundation" "$(cat <<'EOF'
## Goal
Evolve the Audio Memory Map prototype into a disaster-signal backend: geo-tagged signals with auto-transcription, region/bbox filtering, offline batch sync, and basic write auth.

## Exit criteria
- [ ] `POST /signals` with audio returns auto-transcript
- [ ] `GET /signals?region_id=` and bbox filters work
- [ ] `POST /sync/batch` is idempotent on `(client_id, local_id)`
- [ ] Write endpoints require region token; reads are public
- [ ] `pytest tests/` passes

## Child tickets
P0-1 through P0-14 (see linked issues)

## Branch
`feature/phase-0-disaster-signals`
EOF
)"

create_issue "[P0-1] Define signal & region Pydantic models" "$(cat <<EOF
Part of ${EPIC_URL}

**Estimate:** 0.5 day  
**Blocked by:** —  
**Blocks:** P0-3, P0-4, P0-5

## Description
Introduce typed schemas for the disaster signal model.

## Files
- \`backend/models/signal.py\` (new)
- \`backend/models/region.py\` (new)
- \`backend/models/__init__.py\` (new)

## SignalCreate fields
\`type\`, \`urgency\`, \`region_id\`, \`lat\`, \`lon\`, \`accuracy_m\`, \`title\`, \`transcript\`, \`client_id\`, \`local_id\`, \`captured_at\`, \`captured_offline\`, \`categories\`

## SignalResponse fields
All create fields plus: \`id\`, \`status\`, \`audio_ref\`, \`language_detected\`, \`transcript_original\`, \`created_at\`, \`synced_at\`, \`embedding\`

## Acceptance criteria
- [ ] Enums and field validators defined (lat ∈ [-90, 90], lon ∈ [-180, 180])
- [ ] \`SignalCreate\` rejects unknown \`type\` / \`urgency\` with 422
- [ ] Models exported from \`backend/models/__init__.py\`
- [ ] OpenAPI docs show new schemas at \`/docs\`
EOF
)"

create_issue "[P0-2] PostgreSQL + PostGIS schema migrations" "$(cat <<EOF
Part of ${EPIC_URL}

**Estimate:** 1 day  
**Blocked by:** P0-12  
**Blocks:** P0-3

## Description
Replace ad-hoc \`CREATE TABLE IF NOT EXISTS\` in \`CloudStorage\` with versioned SQL migrations.

## Files
- \`backend/db/migrations/001_init_postgis.sql\` (new)
- \`backend/db/migrations/002_signals_and_regions.sql\` (new)
- \`backend/db/connection.py\` (new)
- \`backend/storage.py\` — remove inline DDL

## Tables
- \`regions\` — id, name, bbox columns, default_language, write_token_hash, created_at
- \`signals\` — full disaster signal schema with PostGIS \`geom\`, unique \`(client_id, local_id)\`

## Acceptance criteria
- [ ] Migrations run on fresh Postgres 15+ with PostGIS
- [ ] \`(client_id, local_id)\` unique constraint prevents duplicate sync uploads
- [ ] \`connection.py\` exposes \`get_db_connection()\` using \`POSTGRES_URL\`
- [ ] Old \`memories\` table not created by new code path
EOF
)"

create_issue "[P0-3] Refactor storage layer for signals & regions" "$(cat <<EOF
Part of ${EPIC_URL}

**Estimate:** 1.5 days  
**Blocked by:** P0-1, P0-2  
**Blocks:** P0-4, P0-5, P0-9

## Description
Extend \`BaseStorage\` with signal/region methods. Keep \`LocalStorage\` working for dev without Postgres.

## Files
- \`backend/storage.py\`
- \`data/regions.json\` (new)
- \`data/signals.json\` (rename from \`memories.json\` with migration helper)

## New methods
\`save_signal\`, \`get_signal\`, \`list_signals\`, \`get_signal_by_client_local\`, \`save_region\`, \`get_region\`, \`list_regions\`, \`verify_region_write_token\`

## Acceptance criteria
- [ ] \`get_storage_client()\` works in LOCAL and CLOUD modes
- [ ] \`save_signal\` persists all Phase 0 fields
- [ ] \`list_signals(region_id=..., since=...)\` works in both backends
- [ ] \`get_signal_by_client_local\` enables idempotent retry
- [ ] Legacy \`list_memories()\` delegates to \`list_signals()\` with deprecation log
EOF
)"

create_issue "[P0-4] Signal API routes (POST/GET /signals)" "$(cat <<'EOF'
Part of https://github.com/rebeccachery/audio-memory-map/issues/1

**Estimate:** 1 day  
**Blocked by:** P0-3  
**Blocks:** P0-6, P0-8, P0-10, P0-11

## Description
Add primary signal endpoints. Deprecate `/memories` with alias routes for one release.

## Endpoints
| Method | Path | Notes |
|--------|------|-------|
| POST | `/signals` | Multipart: audio + SignalCreate fields |
| GET | `/signals` | Query: region_id, since, type, urgency, status, limit, offset |
| GET | `/signals/{id}` | Single signal |
| GET | `/signals/{id}/audio` | Stream audio |
| POST/GET | `/memories` | Deprecated alias with Deprecation header |

## Acceptance criteria
- [ ] POST with WAV/MP3/WebM returns 201 + full signal object
- [ ] GET by region_id returns only signals for that region
- [ ] GET with since= ISO8601 returns delta correctly
- [ ] Deprecated /memories routes still work
- [ ] 404 on missing signal/audio; 422 on invalid enums
EOF
)"

create_issue "[P0-5] Regions API routes" "$(cat <<EOF
Part of ${EPIC_URL}

**Estimate:** 0.5 day  
**Blocked by:** P0-3  
**Blocks:** P0-6, P0-10

## Description
Minimal region management for pilot deployment.

## Endpoints
- \`GET /regions\` — public list (no write token exposed)
- \`GET /regions/{id}\` — single region
- \`POST /regions\` — admin key required; returns write_token once at creation

## Files
- \`backend/routers/regions.py\` or \`backend/main.py\`
- \`backend/scripts/seed_region.py\` (new)

## Acceptance criteria
- [ ] POST /regions returns { region, write_token } — token shown only at creation
- [ ] GET /regions never exposes write_token_hash
- [ ] Seed script creates pilot region in local and cloud modes
- [ ] Region bbox validated: min_lat < max_lat, min_lon < max_lon
EOF
)"

create_issue "[P0-6] Bbox & geospatial filtering on GET /signals" "$(cat <<EOF
Part of ${EPIC_URL}

**Estimate:** 0.5 day  
**Blocked by:** P0-4, P0-5  
**Blocks:** P0-13

## Description
Allow coordinators to query signals within a map viewport.

## Query params
\`min_lat\`, \`max_lat\`, \`min_lon\`, \`max_lon\`, \`region_id\`, \`since\`

## Rules
- POST /signals with coords outside region bbox → 422
- Cloud mode uses PostGIS index; local mode uses Python filter

## Acceptance criteria
- [ ] Viewport bbox query returns correct subset
- [ ] POST with coords outside region bbox returns 422
- [ ] Empty/invalid bbox returns 422
EOF
)"

create_issue "[P0-7] Whisper STT service module" "$(cat <<EOF
Part of ${EPIC_URL}

**Estimate:** 1 day  
**Blocked by:** —  
**Blocks:** P0-8

## Description
Standalone transcription service with local Whisper and OpenAI API fallback.

## Files
- \`backend/services/stt.py\` (new)

## Env vars
\`STT_PROVIDER\` (local|openai), \`WHISPER_MODEL\`, \`OPENAI_API_KEY\`

## Interface
\`transcribe_audio(audio_bytes, filename) -> TranscriptionResult(text, language, duration_s)\`

## Acceptance criteria
- [ ] Unit test with sample WAV returns non-empty transcript
- [ ] Language detection returned (e.g. en, ht)
- [ ] Missing/unreadable audio returns empty transcript without raising
- [ ] STT_PROVIDER=openai works with valid API key
- [ ] ffmpeg dependency documented in README
EOF
)"

create_issue "[P0-8] Integrate STT into signal creation pipeline" "$(cat <<EOF
Part of ${EPIC_URL}

**Estimate:** 0.5 day  
**Blocked by:** P0-4, P0-7  
**Blocks:** P0-13

## Description
Wire STT into POST /signals and batch sync. Replace manual transcript as primary input.

## Logic
- If no transcript provided → run STT → populate transcript_original, language_detected, audio_duration_s
- Auto-generate title from first 60 chars of transcript if omitted
- STT failure still creates signal with empty transcript (201, not 500)

## Acceptance criteria
- [ ] POST /signals without transcript returns populated transcript_original
- [ ] language_detected stored and returned
- [ ] Manual transcript override skips STT
- [ ] STT failure does not fail upload
EOF
)"

create_issue "[P0-9] POST /sync/batch with idempotency" "$(cat <<EOF
Part of ${EPIC_URL}

**Estimate:** 1.5 days  
**Blocked by:** P0-3  
**Blocks:** P0-10, P0-13

## Description
Offline clients upload multiple signals in one request. Duplicate (client_id, local_id) pairs return existing record.

## Request
JSON payload + multipart audio files keyed as \`audio_{local_id}\`

## Response per item
\`{ local_id, status: created|duplicate|error, signal_id, error }\`

## Acceptance criteria
- [ ] Batch of 3 items creates 3 signals
- [ ] Re-submitting same batch returns 3 duplicate results, no duplicate DB rows
- [ ] Mixed batch (1 new + 1 duplicate) handled correctly
- [ ] Item missing audio returns error for that item only
- [ ] Max batch size enforced (default 20, SYNC_BATCH_MAX env)
EOF
)"

create_issue "[P0-10] Write auth: region token + admin API key middleware" "$(cat <<EOF
Part of ${EPIC_URL}

**Estimate:** 1 day  
**Blocked by:** P0-4, P0-9  
**Blocks:** P0-13

## Description
Protect write endpoints. Read endpoints stay public for Phase 0.

## Files
- \`backend/auth.py\` (new)

## Auth rules
| Endpoint | Auth |
|----------|------|
| POST /signals | X-Region-Token matching region_id |
| POST /sync/batch | Same (single-region batches in P0) |
| POST /regions | X-Admin-Key |
| GET /* | No auth |

## Acceptance criteria
- [ ] POST /signals without token → 401
- [ ] Wrong token → 403
- [ ] Valid token → 201
- [ ] GET /signals works without auth
- [ ] Tokens never logged after initial creation
EOF
)"

create_issue "[P0-11] Migrate local JSON data (memories → signals)" "$(cat <<EOF
Part of ${EPIC_URL}

**Estimate:** 0.5 day  
**Blocked by:** P0-4  
**Blocks:** —

## Description
One-time migration for existing dev data. Update Streamlit to use new API.

## Files
- \`backend/scripts/migrate_memories_to_signals.py\` (new)
- \`frontend/streamlit_app.py\` — call /signals, add region_id/type/urgency, X-Region-Token header

## Acceptance criteria
- [ ] Migration script is idempotent
- [ ] Existing audio files in uploads/ remain reachable
- [ ] Streamlit upload flow works against new API
- [ ] memories.json.bak preserved
EOF
)"

create_issue "[P0-12] Dev infrastructure: Docker Compose for Postgres + PostGIS" "$(cat <<'EOF'
Part of https://github.com/rebeccachery/audio-memory-map/issues/1

**Estimate:** 0.5 day  
**Blocked by:** —  
**Blocks:** P0-2

## Description
One-command local Postgres for cloud-mode development.

## Files
- `docker-compose.yml` (new)
- `Makefile` or `scripts/dev.sh` (optional)

## Acceptance criteria
- [ ] docker compose up -d starts Postgres with PostGIS
- [ ] Migrations run against POSTGRES_URL
- [ ] Documented in README under "Cloud mode local dev"
EOF
)"

create_issue "[P0-13] Phase 0 integration tests" "$(cat <<EOF
Part of ${EPIC_URL}

**Estimate:** 1.5 days  
**Blocked by:** P0-6, P0-8, P0-9, P0-10  
**Blocks:** P0-14

## Description
Automated tests covering Phase 0 exit criteria.

## Files
- \`tests/conftest.py\`, \`tests/test_signals.py\`, \`tests/test_sync_batch.py\`, \`tests/test_regions.py\`, \`tests/test_auth.py\`
- \`requirements-dev.txt\`
- \`tests/fixtures/sample.wav\`

## Acceptance criteria
- [ ] pytest tests/ passes with STORAGE_TYPE=LOCAL
- [ ] STT mocked in tests (no Whisper download in CI)
- [ ] Coverage for all new endpoints
EOF
)"

create_issue "[P0-14] Documentation & env updates" "$(cat <<EOF
Part of ${EPIC_URL}

**Estimate:** 0.5 day  
**Blocked by:** P0-13  
**Blocks:** —

## Description
Bring README and env template in line with Phase 0.

## Files
- \`README.md\`, \`.env.example\`, \`requirements.txt\`

## Acceptance criteria
- [ ] README curl example creates a signal end-to-end
- [ ] All new env vars documented (ADMIN_API_KEY, STT_PROVIDER, SYNC_BATCH_MAX, etc.)
- [ ] Phase 0 exit criteria checklist in README
- [ ] Deprecated /memories notice
EOF
)"

echo ""
echo "Done. All Phase 0 tickets ensured in $REPO"
