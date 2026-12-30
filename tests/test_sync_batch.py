import io
import json
import uuid

from fastapi.testclient import TestClient

import backend.main as main_module
from backend.main import app

client = TestClient(app)


def _batch(region_id, client_id, items, audio_local_ids=None, token="tok"):
    if audio_local_ids is None:
        audio_local_ids = [item["local_id"] for item in items]
    files = {
        f"audio_{local_id}": (f"{local_id}.wav", io.BytesIO(b"AUDIO"), "audio/wav")
        for local_id in audio_local_ids
    }
    data = {"region_id": region_id, "client_id": client_id, "items": json.dumps(items)}
    headers = {"X-Region-Token": token} if token is not None else {}
    return client.post("/sync/batch", data=data, files=files, headers=headers)


def test_batch_of_three_creates_three_signals(region):
    items = [
        {"local_id": "a", "type": "need", "lat": 18.5, "lon": -72.5},
        {"local_id": "b", "type": "hazard", "lat": 18.5, "lon": -72.5},
        {"local_id": "c", "type": "resource", "lat": 18.5, "lon": -72.5},
    ]
    response = _batch(region, "device-1", items)
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [r["status"] for r in results] == ["created", "created", "created"]
    assert len(main_module.storage.list_signals(region_id=region)) == 3


def test_resubmitting_same_batch_returns_duplicates_without_new_rows(region):
    items = [
        {"local_id": "a", "type": "need", "lat": 18.5, "lon": -72.5},
        {"local_id": "b", "type": "hazard", "lat": 18.5, "lon": -72.5},
        {"local_id": "c", "type": "resource", "lat": 18.5, "lon": -72.5},
    ]
    _batch(region, "device-1", items)

    response = _batch(region, "device-1", items)
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [r["status"] for r in results] == ["duplicate", "duplicate", "duplicate"]
    assert len(main_module.storage.list_signals(region_id=region)) == 3


def test_mixed_batch_handles_new_and_duplicate_items(region):
    _batch(region, "device-1", [{"local_id": "a", "type": "need", "lat": 18.5, "lon": -72.5}])

    response = _batch(
        region, "device-1",
        [
            {"local_id": "a", "type": "need", "lat": 18.5, "lon": -72.5},
            {"local_id": "d", "type": "status", "lat": 18.5, "lon": -72.5},
        ],
    )
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [r["status"] for r in results] == ["duplicate", "created"]


def test_item_missing_audio_errors_without_failing_whole_batch(region):
    items = [
        {"local_id": "has-audio", "type": "need", "lat": 18.5, "lon": -72.5},
        {"local_id": "no-audio", "type": "need", "lat": 18.5, "lon": -72.5},
    ]
    response = _batch(region, "device-1", items, audio_local_ids=["has-audio"])
    assert response.status_code == 200, response.text
    results = {r["local_id"]: r for r in response.json()["results"]}
    assert results["has-audio"]["status"] == "created"
    assert results["no-audio"]["status"] == "error"
    assert "audio" in results["no-audio"]["error"]


def test_batch_exceeding_max_size_returns_422(region, monkeypatch):
    monkeypatch.setenv("SYNC_BATCH_MAX", "2")
    items = [{"local_id": f"x{i}", "type": "need", "lat": 18.5, "lon": -72.5} for i in range(3)]
    response = _batch(region, "device-1", items)
    assert response.status_code == 422


def test_batch_item_outside_region_bbox_errors_for_that_item_only(region):
    items = [
        {"local_id": "inside", "type": "need", "lat": 18.5, "lon": -72.5},
        {"local_id": "outside", "type": "need", "lat": 0.0, "lon": 0.0},
    ]
    response = _batch(region, "device-1", items)
    results = {r["local_id"]: r for r in response.json()["results"]}
    assert results["inside"]["status"] == "created"
    assert results["outside"]["status"] == "error"


def test_batch_invalid_region_id_format_returns_422():
    response = _batch("not-a-uuid", "device-1", [{"local_id": "a", "type": "need", "lat": 18.5, "lon": -72.5}])
    assert response.status_code == 422


def test_batch_missing_region_client_or_items_returns_422(region):
    response = client.post(
        "/sync/batch",
        data={"region_id": region, "client_id": "device-1"},
        headers={"X-Region-Token": "tok"},
    )
    assert response.status_code == 422


def test_batch_malformed_items_json_returns_422(region):
    response = client.post(
        "/sync/batch",
        data={"region_id": region, "client_id": "device-1", "items": "not-json"},
        headers={"X-Region-Token": "tok"},
    )
    assert response.status_code == 422


def test_batch_item_without_local_id_errors_for_that_item_only(region):
    items = [
        {"local_id": "good", "type": "need", "lat": 18.5, "lon": -72.5},
        {"type": "need", "lat": 18.5, "lon": -72.5},
    ]
    response = _batch(region, "device-1", items, audio_local_ids=["good"])
    results = response.json()["results"]
    assert results[0]["status"] == "created"
    assert results[1]["status"] == "error"


def test_batch_item_without_transcript_uses_stt_result(region, monkeypatch):
    from unittest.mock import MagicMock
    from backend.services.stt import TranscriptionResult

    mock = MagicMock(return_value=TranscriptionResult(text="Hazard reported", language="en", duration_s=1.8))
    monkeypatch.setattr(main_module, "transcribe_audio", mock)

    items = [{"local_id": "a", "type": "hazard", "lat": 18.5, "lon": -72.5}]
    response = _batch(region, "device-1", items)
    assert response.status_code == 200, response.text

    signal_id = response.json()["results"][0]["signal_id"]
    signal = main_module.storage.get_signal(signal_id)
    assert signal["transcript_original"] == "Hazard reported"
    assert signal["language_detected"] == "en"
    assert signal["audio_duration_s"] == 1.8
    mock.assert_called_once()


def test_batch_item_with_manual_transcript_skips_stt(region, monkeypatch):
    from unittest.mock import MagicMock

    mock = MagicMock()
    monkeypatch.setattr(main_module, "transcribe_audio", mock)

    items = [{"local_id": "a", "type": "hazard", "lat": 18.5, "lon": -72.5, "transcript": "Manual note"}]
    response = _batch(region, "device-1", items)
    assert response.status_code == 200, response.text

    signal_id = response.json()["results"][0]["signal_id"]
    signal = main_module.storage.get_signal(signal_id)
    assert signal["transcript_original"] == "Manual note"
    mock.assert_not_called()
