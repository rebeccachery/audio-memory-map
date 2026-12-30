import json
import logging
import os
import secrets
from datetime import datetime
from typing import Optional
from uuid import UUID

from fastapi import Depends, FastAPI, Header, Request, UploadFile, File, Form, HTTPException, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError

from backend.models import (
    RegionCreate,
    RegionCreateResult,
    RegionResponse,
    SignalCreate,
    SignalFilters,
    SignalResponse,
    SignalType,
    SyncBatchResponse,
    TranscriptStatus,
    UrgencyLevel,
    default_title,
)
from backend.auth import require_admin_key, require_region_write_token
from backend.services.stt import TranscriptionResult, transcribe_audio
from backend.storage import get_storage_client

DEFAULT_SYNC_BATCH_MAX = 20

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Disaster Audio Map API",
    description="Voice-first, location-aware community signal network API.",
    version="0.2.0",
)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

storage = get_storage_client()


@app.exception_handler(ValidationError)
async def pydantic_validation_exception_handler(request, exc: ValidationError):
    # A model with a cross-field @model_validator (e.g. SignalFilters' bbox
    # check) raises this directly when FastAPI builds it as a Depends()
    # dependency from query params — it isn't a RequestValidationError, so
    # without this handler it would surface as an unhandled 500.
    return await request_validation_exception_handler(request, RequestValidationError(exc.errors()))


def _infer_audio_content_type(audio_ref: str) -> str:
    if audio_ref.endswith(".mp3"):
        return "audio/mpeg"
    if audio_ref.endswith(".ogg"):
        return "audio/ogg"
    if audio_ref.endswith(".webm"):
        return "audio/webm"
    return "audio/wav"


def _mark_deprecated(response: Response) -> None:
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = '</signals>; rel="successor-version"'


REGION_CONFLICT_DETAIL = "client_id and local_id were already used for a signal in another region"


def _same_region(record: dict, region_id) -> bool:
    return str(record["region_id"]) == str(region_id)


async def _run_stt(audio_bytes: bytes, filename: str, language: Optional[str]) -> dict:
    """Transcribe off the event loop (it's a blocking, CPU-bound call) and
    return the signal fields it fills in. transcribe_audio() is contracted to
    never raise, but the try/except here is cheap insurance against that
    contract being violated by a future bug — a broken transcript must
    never fail the whole upload.
    """
    try:
        result = await run_in_threadpool(transcribe_audio, audio_bytes, filename, language)
    except Exception:
        logger.exception("transcribe_audio raised")
        result = TranscriptionResult(text="", failed=True)

    if result.failed:
        status = TranscriptStatus.FAILED
    elif result.text:
        status = TranscriptStatus.TRANSCRIBED
    else:
        status = TranscriptStatus.NO_SPEECH
    return {
        "transcript_original": result.text,
        "transcript_status": status,
        "transcript_model": result.model,
        "language_detected": result.language,
        "audio_duration_s": result.duration_s,
    }


async def _resolve_transcript(payload: SignalCreate, audio_bytes: bytes, filename: str, language: Optional[str]) -> dict:
    """A transcript typed by a person always wins; otherwise run STT."""
    if payload.transcript:
        return {"transcript_original": payload.transcript, "transcript_status": TranscriptStatus.PROVIDED}
    return await _run_stt(audio_bytes, filename, language)


@app.get("/")
def home():
    return {"message": "Audio Memory Map API is running!"}

@app.get("/health")
def health():
    return {"status": "healthy"}


@app.post("/signals/validate", response_model=SignalResponse, tags=["signals"])
def validate_signal(payload: SignalCreate):
    """Validate signal payload and return the expected response shape."""
    return SignalResponse.from_create(
        payload,
        audio_ref="preview.wav",
        transcript_original=payload.transcript or "",
    )


@app.post("/regions/validate", response_model=RegionResponse, tags=["regions"])
def validate_region(payload: RegionCreate):
    """Validate region payload and return the expected response shape."""
    return RegionResponse.from_create(payload)


@app.get("/signals/filters", response_model=SignalFilters, tags=["signals"])
def signal_filters(filters: SignalFilters = Depends()):
    """Validate list/filter query parameters for signal queries."""
    return filters


@app.post("/regions", response_model=RegionCreateResult, status_code=201, tags=["regions"])
def create_region(payload: RegionCreate, x_admin_key: Optional[str] = Header(None)):
    require_admin_key(x_admin_key)

    write_token = secrets.token_urlsafe(32)
    try:
        stored = storage.save_region(RegionResponse.from_create(payload).model_dump(), write_token)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return RegionCreateResult(region=RegionResponse(**stored), write_token=write_token)


@app.get("/regions", response_model=list[RegionResponse], tags=["regions"])
def list_regions():
    try:
        records = storage.list_regions()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return [RegionResponse(**record) for record in records]


@app.get("/regions/{region_id}", response_model=RegionResponse, tags=["regions"])
def get_region(region_id: UUID):
    try:
        record = storage.get_region(str(region_id))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    if record is None:
        raise HTTPException(status_code=404, detail="Region not found")

    return RegionResponse(**record)


@app.post(
    "/signals",
    response_model=SignalResponse,
    status_code=201,
    tags=["signals"],
    responses={
        200: {"model": SignalResponse, "description": "Already received: the stored signal for this client_id and local_id"},
        409: {"description": REGION_CONFLICT_DETAIL},
    },
)
async def create_signal(
    response: Response,
    region_id: UUID = Form(...),
    type: SignalType = Form(...),
    lat: float = Form(..., ge=-90, le=90),
    lon: float = Form(..., ge=-180, le=180),
    urgency: UrgencyLevel = Form(UrgencyLevel.NORMAL),
    accuracy_m: Optional[float] = Form(None, gt=0),
    title: Optional[str] = Form(None, max_length=200),
    transcript: Optional[str] = Form(None),
    client_id: Optional[str] = Form(None, max_length=128),
    local_id: Optional[str] = Form(None, max_length=128),
    captured_at: Optional[datetime] = Form(None),
    captured_offline: bool = Form(False),
    categories: Optional[str] = Form(None, description="Comma-separated category tags"),
    audio: UploadFile = File(...),
    x_region_token: Optional[str] = Header(None),
):
    require_region_write_token(storage, str(region_id), x_region_token)

    try:
        region = storage.get_region(str(region_id))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    if region is None:
        raise HTTPException(status_code=422, detail="region_id does not reference an existing region")

    if not (region["min_lat"] <= lat <= region["max_lat"] and region["min_lon"] <= lon <= region["max_lon"]):
        raise HTTPException(status_code=422, detail="lat/lon is outside the region's bounding box")

    payload = SignalCreate(
        region_id=region_id,
        type=type,
        lat=lat,
        lon=lon,
        urgency=urgency,
        accuracy_m=accuracy_m,
        title=title,
        transcript=transcript,
        client_id=client_id,
        local_id=local_id,
        captured_at=captured_at,
        captured_offline=captured_offline,
        categories=categories.split(",") if categories else [],
    )

    # A retry of a report we already have: answer before storing the audio
    # again or paying for a second transcription.
    if client_id is not None and local_id is not None:
        try:
            existing = storage.get_signal_by_client_local(client_id, local_id)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))
        if existing is not None:
            if not _same_region(existing, region_id):
                raise HTTPException(status_code=409, detail=REGION_CONFLICT_DETAIL)
            response.status_code = 200
            return SignalResponse(**existing)

    try:
        audio_bytes = await audio.read()
        audio_ref = storage.save_audio(audio_bytes, audio.filename)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    transcript_fields = await _resolve_transcript(payload, audio_bytes, audio.filename, region.get("default_language"))
    signal = SignalResponse.from_create(payload, audio_ref=audio_ref, **transcript_fields)

    try:
        stored = storage.save_signal(signal.model_dump())
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    # A concurrent retry can be stored between the check above and this save.
    if str(stored["id"]) != str(signal.id):
        if not _same_region(stored, region_id):
            raise HTTPException(status_code=409, detail=REGION_CONFLICT_DETAIL)
        response.status_code = 200

    return SignalResponse(**stored)


@app.get("/signals", response_model=list[SignalResponse], tags=["signals"])
def list_signals(filters: SignalFilters = Depends()):
    try:
        records = storage.list_signals(
            region_id=str(filters.region_id) if filters.region_id else None,
            since=filters.since,
            type=filters.type.value if filters.type else None,
            urgency=filters.urgency.value if filters.urgency else None,
            status=filters.status.value if filters.status else None,
            min_lat=filters.min_lat,
            max_lat=filters.max_lat,
            min_lon=filters.min_lon,
            max_lon=filters.max_lon,
            limit=filters.limit,
            offset=filters.offset,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return [SignalResponse(**record) for record in records]


@app.get("/signals/{signal_id}", response_model=SignalResponse, tags=["signals"])
def get_signal(signal_id: UUID):
    try:
        record = storage.get_signal(str(signal_id))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    if record is None:
        raise HTTPException(status_code=404, detail="Signal not found")

    return SignalResponse(**record)


@app.get("/signals/{signal_id}/audio", tags=["signals"])
def get_signal_audio(signal_id: UUID):
    try:
        record = storage.get_signal(str(signal_id))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    if record is None:
        raise HTTPException(status_code=404, detail="Signal not found")

    try:
        audio_bytes = storage.get_audio_bytes(record["audio_ref"])
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Audio file not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return Response(content=audio_bytes, media_type=_infer_audio_content_type(record["audio_ref"]))


@app.post("/signals/{signal_id}/transcribe", response_model=SignalResponse, tags=["signals"])
async def retranscribe_signal(signal_id: UUID, x_region_token: Optional[str] = Header(None)):
    """Run speech-to-text again on a stored signal: after a failure, or to
    redo it with a better model. A transcript typed by a person is never
    overwritten (409), and a failed attempt never erases an existing one (502).
    """
    try:
        record = storage.get_signal(str(signal_id))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    if record is None:
        raise HTTPException(status_code=404, detail="Signal not found")

    require_region_write_token(storage, str(record["region_id"]), x_region_token)

    signal = SignalResponse(**record)
    # No status means it predates transcript_status: any text may be a person's.
    typed_by_person = signal.transcript_status == TranscriptStatus.PROVIDED or (
        signal.transcript_status is None and signal.transcript_original
    )
    if typed_by_person:
        raise HTTPException(status_code=409, detail="This signal's transcript was not written by speech-to-text")

    try:
        region = storage.get_region(str(signal.region_id))
        audio_bytes = storage.get_audio_bytes(signal.audio_ref)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Audio file not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    fields = await _run_stt(audio_bytes, signal.audio_ref, region.get("default_language") if region else None)
    if fields["transcript_status"] == TranscriptStatus.FAILED:
        raise HTTPException(status_code=502, detail="Speech-to-text failed; see the server log")

    # Refresh the title only if it was generated from the old transcript.
    if signal.title == default_title(signal.type, signal.transcript_original):
        fields["title"] = default_title(signal.type, fields["transcript_original"])

    try:
        updated = storage.update_transcript(str(signal_id), fields)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    if updated is None:
        raise HTTPException(status_code=404, detail="Signal not found")
    return SignalResponse(**updated)


def _duplicate_result(local_id: str, record: dict, region_id: str) -> dict:
    if not _same_region(record, region_id):
        return {"local_id": local_id, "status": "error", "error": REGION_CONFLICT_DETAIL}
    return {"local_id": local_id, "status": "duplicate", "signal_id": record["id"]}


@app.post("/sync/batch", response_model=SyncBatchResponse, tags=["sync"])
async def sync_batch(request: Request):
    """Offline clients upload multiple signals in one request. Each item's
    audio is a separate multipart file part named audio_{local_id}. Duplicate
    (client_id, local_id) pairs return the existing signal instead of erroring.
    """
    form = await request.form()

    region_id = form.get("region_id")
    client_id = form.get("client_id")
    items_raw = form.get("items")

    if not region_id or not client_id or not items_raw:
        raise HTTPException(status_code=422, detail="region_id, client_id, and items are required")

    try:
        region_id = str(UUID(str(region_id)))
    except ValueError:
        raise HTTPException(status_code=422, detail="region_id must be a valid UUID")

    require_region_write_token(storage, region_id, request.headers.get("x-region-token"))

    try:
        items = json.loads(items_raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="items must be a JSON array")

    if not isinstance(items, list) or not items:
        raise HTTPException(status_code=422, detail="items must be a non-empty JSON array")

    batch_max = int(os.getenv("SYNC_BATCH_MAX", str(DEFAULT_SYNC_BATCH_MAX)))
    if len(items) > batch_max:
        raise HTTPException(status_code=422, detail=f"batch exceeds max size of {batch_max}")

    try:
        region = storage.get_region(region_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    if region is None:
        raise HTTPException(status_code=422, detail="region_id does not reference an existing region")

    results = []
    for index, item in enumerate(items):
        has_local_id = isinstance(item, dict) and item.get("local_id")
        local_id = str(item["local_id"]) if has_local_id else f"__missing_local_id_{index}__"

        if not has_local_id:
            results.append({"local_id": local_id, "status": "error", "error": "item requires a local_id"})
            continue

        try:
            existing = storage.get_signal_by_client_local(client_id, local_id)
        except Exception as e:
            results.append({"local_id": local_id, "status": "error", "error": str(e)})
            continue

        if existing is not None:
            results.append(_duplicate_result(local_id, existing, region_id))
            continue

        audio_field = form.get(f"audio_{local_id}")
        if audio_field is None or not hasattr(audio_field, "read"):
            results.append({"local_id": local_id, "status": "error", "error": "missing audio file"})
            continue

        try:
            payload = SignalCreate(
                region_id=region_id,
                client_id=client_id,
                local_id=local_id,
                type=item.get("type"),
                lat=item.get("lat"),
                lon=item.get("lon"),
                urgency=item.get("urgency", UrgencyLevel.NORMAL),
                accuracy_m=item.get("accuracy_m"),
                title=item.get("title"),
                transcript=item.get("transcript"),
                captured_at=item.get("captured_at"),
                captured_offline=item.get("captured_offline", True),
                categories=item.get("categories", []),
            )
        except ValidationError as e:
            results.append({"local_id": local_id, "status": "error", "error": str(e)})
            continue

        if not (region["min_lat"] <= payload.lat <= region["max_lat"] and region["min_lon"] <= payload.lon <= region["max_lon"]):
            results.append({"local_id": local_id, "status": "error", "error": "lat/lon is outside the region's bounding box"})
            continue

        try:
            audio_bytes = await audio_field.read()
            audio_ref = storage.save_audio(audio_bytes, audio_field.filename)
            transcript_fields = await _resolve_transcript(
                payload, audio_bytes, audio_field.filename, region.get("default_language"),
            )
            signal = SignalResponse.from_create(payload, audio_ref=audio_ref, **transcript_fields)
            stored = storage.save_signal(signal.model_dump())
        except Exception as e:
            results.append({"local_id": local_id, "status": "error", "error": str(e)})
            continue

        if str(stored["id"]) != str(signal.id):
            # A concurrent retry stored this item first.
            results.append(_duplicate_result(local_id, stored, region_id))
            continue

        results.append({"local_id": local_id, "status": "created", "signal_id": signal.id})

    return SyncBatchResponse(results=results)


# --- Deprecated: superseded by /signals (P0-4). Kept as an alias so existing
# clients (e.g. the current Streamlit frontend) keep working until P0-11. ---

@app.post("/memories", deprecated=True)
async def create_memory(
    response: Response,
    title: str = Form(...),
    lat: float = Form(...),
    lon: float = Form(...),
    transcript: str = Form(""),
    audio: UploadFile = File(...)
):
    _mark_deprecated(response)
    try:
        file_bytes = await audio.read()
        audio_ref = storage.save_audio(file_bytes, audio.filename)
        mock_embedding = [0.0] * 128
        memory = storage.save_memory(
            title=title,
            lat=lat,
            lon=lon,
            audio_ref=audio_ref,
            transcript=transcript,
            embedding=mock_embedding,
        )
        return {"status": "success", "memory": memory}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/memories", deprecated=True)
def list_memories(response: Response):
    _mark_deprecated(response)
    try:
        return storage.list_memories()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/memories/{memory_ref}/audio", deprecated=True)
def get_memory_audio(memory_ref: str):
    try:
        audio_bytes = storage.get_audio_bytes(memory_ref)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Audio file not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    resp = Response(content=audio_bytes, media_type=_infer_audio_content_type(memory_ref))
    _mark_deprecated(resp)
    return resp
