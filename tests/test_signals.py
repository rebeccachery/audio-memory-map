import io
import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient

import backend.main as main_module
from backend.main import app

client = TestClient(app)


def _post_signal(region_id, lat, lon, token="tok", **extra_data):
    data = {"region_id": region_id, "type": "need", "lat": str(lat), "lon": str(lon)}
    data.update(extra_data)
    headers = {"X-Region-Token": token} if token is not None else {}
    return client.post(
        "/signals",
        data=data,
        files={"audio": ("clip.wav", io.BytesIO(b"RIFF"), "audio/wav")},
        headers=headers,
    )


def test_create_signal_returns_201_with_full_signal(region):
    response = _post_signal(region, 18.5, -72.5, transcript="need water", categories="water, urgent")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["type"] == "need"
    assert body["region_id"] == region
    assert body["categories"] == ["water", "urgent"]
    assert body["transcript_original"] == "need water"


def test_create_signal_with_real_wav_file_roundtrips_audio(region, sample_wav_bytes):
    response = client.post(
        "/signals",
        data={"region_id": region, "type": "need", "lat": "18.5", "lon": "-72.5"},
        files={"audio": ("sample.wav", io.BytesIO(sample_wav_bytes), "audio/wav")},
        headers={"X-Region-Token": "tok"},
    )
    assert response.status_code == 201, response.text
    signal_id = response.json()["id"]

    audio_response = client.get(f"/signals/{signal_id}/audio")
    assert audio_response.status_code == 200
    assert audio_response.content == sample_wav_bytes
    assert audio_response.headers["content-type"] == "audio/wav"


def test_create_signal_without_transcript_uses_stt_result(region, monkeypatch, sample_wav_bytes):
    from unittest.mock import MagicMock
    from backend.services.stt import TranscriptionResult

    mock = MagicMock(return_value=TranscriptionResult(text="Need water urgently", language="en", duration_s=3.2))
    monkeypatch.setattr(main_module, "transcribe_audio", mock)

    response = client.post(
        "/signals",
        data={"region_id": region, "type": "need", "lat": "18.5", "lon": "-72.5"},
        files={"audio": ("sample.wav", io.BytesIO(sample_wav_bytes), "audio/wav")},
        headers={"X-Region-Token": "tok"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["transcript_original"] == "Need water urgently"
    assert body["language_detected"] == "en"
    assert body["audio_duration_s"] == 3.2
    mock.assert_called_once()


def test_create_signal_with_manual_transcript_skips_stt(region, monkeypatch):
    from unittest.mock import MagicMock

    mock = MagicMock()
    monkeypatch.setattr(main_module, "transcribe_audio", mock)

    response = _post_signal(region, 18.5, -72.5, transcript="Manual transcript here")
    assert response.status_code == 201, response.text
    assert response.json()["transcript_original"] == "Manual transcript here"
    mock.assert_not_called()


def test_create_signal_stt_failure_still_creates_signal_with_empty_transcript(region, monkeypatch):
    def _raise(audio_bytes, filename, language=None):
        raise RuntimeError("simulated stt failure")

    monkeypatch.setattr(main_module, "transcribe_audio", _raise)

    response = _post_signal(region, 18.5, -72.5)
    assert response.status_code == 201, response.text
    assert response.json()["transcript_original"] == ""


def test_create_signal_invalid_type_returns_422(region):
    response = _post_signal(region, 18.5, -72.5, type="bogus")
    assert response.status_code == 422


def test_create_signal_outside_region_bbox_returns_422(region):
    response = _post_signal(region, 0.0, 0.0)
    assert response.status_code == 422


def test_get_signal_roundtrip_and_404(region):
    created = _post_signal(region, 18.5, -72.5).json()

    ok = client.get(f"/signals/{created['id']}")
    assert ok.status_code == 200
    assert ok.json()["id"] == created["id"]

    missing = client.get(f"/signals/{uuid.uuid4()}")
    assert missing.status_code == 404


def test_get_signal_audio_roundtrip_and_404(region):
    created = _post_signal(region, 18.5, -72.5).json()

    audio = client.get(f"/signals/{created['id']}/audio")
    assert audio.status_code == 200
    assert audio.content == b"RIFF"

    missing = client.get(f"/signals/{uuid.uuid4()}/audio")
    assert missing.status_code == 404


def test_list_signals_filters_by_region(region):
    other_region_id = str(uuid.uuid4())
    main_module.storage.save_region(
        {"id": other_region_id, "name": "Other", "min_lat": 0, "max_lat": 1,
         "min_lon": 0, "max_lon": 1, "created_at": datetime.now(timezone.utc)},
        write_token="tok2",
    )
    in_region = _post_signal(region, 18.5, -72.5).json()
    _post_signal(other_region_id, 0.5, 0.5, token="tok2")

    response = client.get("/signals", params={"region_id": region})
    assert response.status_code == 200
    ids = [s["id"] for s in response.json()]
    assert ids == [in_region["id"]]


def test_list_signals_since_excludes_earlier_signals(region):
    _post_signal(region, 18.5, -72.5)
    cutoff = datetime.now(timezone.utc).isoformat()

    response = client.get("/signals", params={"since": cutoff})
    assert response.status_code == 200
    assert response.json() == []


def test_list_signals_bbox_returns_correct_subset(region):
    in_viewport = _post_signal(region, 18.5, -72.5, local_id="in").json()
    _post_signal(region, 18.05, -72.95, local_id="out")

    response = client.get(
        "/signals",
        params={"min_lat": 18.4, "max_lat": 18.6, "min_lon": -72.6, "max_lon": -72.4},
    )
    assert response.status_code == 200
    ids = [s["id"] for s in response.json()]
    assert ids == [in_viewport["id"]]


def test_list_signals_partial_bbox_returns_422():
    response = client.get("/signals", params={"min_lat": 18.4})
    assert response.status_code == 422


def test_list_signals_inverted_bbox_returns_422():
    response = client.get(
        "/signals",
        params={"min_lat": 19, "max_lat": 18, "min_lon": -73, "max_lon": -72},
    )
    assert response.status_code == 422


# --- Deprecated /memories alias (superseded by /signals, see P0-4) ---

def test_memories_post_and_get_still_work_and_carry_deprecation_header():
    post_response = client.post(
        "/memories",
        data={"title": "Old memory", "lat": "1.0", "lon": "2.0", "transcript": "hi"},
        files={"audio": ("old.wav", io.BytesIO(b"OLDBYTES"), "audio/wav")},
    )
    assert post_response.status_code == 200, post_response.text
    assert post_response.headers["deprecation"] == "true"
    memory = post_response.json()["memory"]

    list_response = client.get("/memories")
    assert list_response.status_code == 200
    assert list_response.headers["deprecation"] == "true"
    assert any(m["id"] == memory["id"] for m in list_response.json())

    audio_response = client.get(f"/memories/{memory['audio_ref']}/audio")
    assert audio_response.status_code == 200
    assert audio_response.content == b"OLDBYTES"
    assert audio_response.headers["deprecation"] == "true"


def test_memories_audio_missing_returns_404():
    response = client.get("/memories/does-not-exist.wav/audio")
    assert response.status_code == 404
