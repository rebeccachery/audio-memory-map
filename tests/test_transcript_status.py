import io
import json
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

import backend.main as main_module
from backend.main import app
from backend.services.stt import TranscriptionResult, normalize_language

client = TestClient(app)
HEADERS = {"X-Region-Token": "tok"}


@pytest.fixture
def ht_region(region):
    storage = main_module.storage
    regions = storage._load_json(storage.regions_path)
    regions[0]["default_language"] = "ht"
    storage._save_json(storage.regions_path, regions)
    return region


def _stt(monkeypatch, **result):
    mock = MagicMock(return_value=TranscriptionResult(**result))
    monkeypatch.setattr(main_module, "transcribe_audio", mock)
    return mock


def _post(region_id, **extra):
    response = client.post(
        "/signals",
        data={"region_id": region_id, "type": "need", "lat": "18.5", "lon": "-72.5", **extra},
        files={"audio": ("clip.wav", io.BytesIO(b"RIFF"), "audio/wav")},
        headers=HEADERS,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _retry(signal_id, headers=HEADERS):
    return client.post(f"/signals/{signal_id}/transcribe", headers=headers)


@pytest.mark.parametrize("value, expected", [
    ("ht", "ht"), ("HT", "ht"), ("ht-HT", "ht"), ("fr_FR", "fr"), ("auto", None), ("", None), (None, None),
])
def test_normalize_language(value, expected):
    assert normalize_language(value) == expected


def test_region_language_reaches_stt_from_both_endpoints(ht_region, monkeypatch):
    mock = _stt(monkeypatch, text="Nou bezwen dlo")
    _post(ht_region)
    client.post(
        "/sync/batch",
        data={
            "region_id": ht_region, "client_id": "d",
            "items": json.dumps([{"local_id": "a", "type": "need", "lat": 18.5, "lon": -72.5}]),
        },
        files={"audio_a": ("a.wav", io.BytesIO(b"RIFF"), "audio/wav")},
        headers=HEADERS,
    )
    assert [call.args[2] for call in mock.call_args_list] == ["ht", "ht"]


@pytest.mark.parametrize("result, status", [
    ({"text": "Nou bezwen dlo", "model": "m1"}, "transcribed"),
    ({"text": "", "model": "m1"}, "no_speech"),
    ({"text": "", "failed": True}, "failed"),
])
def test_status_tells_silence_from_failure(region, monkeypatch, result, status):
    _stt(monkeypatch, **result)
    signal = _post(region)
    assert signal["transcript_status"] == status
    assert signal["transcript_model"] == result.get("model")


def test_typed_transcript_is_marked_provided_and_never_overwritten(region, monkeypatch):
    signal = _post(region, transcript="Typed by a person")
    assert signal["transcript_status"] == "provided"

    mock = _stt(monkeypatch, text="machine text")
    assert _retry(signal["id"]).status_code == 409
    mock.assert_not_called()


def test_retry_after_failure_fills_in_the_transcript(region, monkeypatch):
    _stt(monkeypatch, text="", failed=True)
    signal = _post(region)
    assert signal["title"] == "need signal"

    _stt(monkeypatch, text="Nou bezwen dlo", model="m2", duration_s=2.0)
    response = _retry(signal["id"])
    assert response.status_code == 200, response.text

    stored = client.get(f"/signals/{signal['id']}").json()
    assert stored == response.json()
    assert stored["transcript_original"] == "Nou bezwen dlo"
    assert stored["transcript_status"] == "transcribed"
    assert stored["transcript_model"] == "m2"
    assert stored["title"] == "Nou bezwen dlo"


def test_retry_keeps_a_title_a_person_wrote(region, monkeypatch):
    _stt(monkeypatch, text="", failed=True)
    signal = _post(region, title="Near the market")
    _stt(monkeypatch, text="Nou bezwen dlo")
    assert _retry(signal["id"]).json()["title"] == "Near the market"


def test_failed_retry_keeps_the_existing_transcript(region, monkeypatch):
    _stt(monkeypatch, text="Nou bezwen dlo")
    signal = _post(region)
    _stt(monkeypatch, text="", failed=True)
    assert _retry(signal["id"]).status_code == 502
    assert client.get(f"/signals/{signal['id']}").json() == signal


def test_retry_requires_the_region_token(region, monkeypatch):
    _stt(monkeypatch, text="", failed=True)
    signal = _post(region)
    assert _retry(signal["id"], headers={}).status_code == 401
    assert _retry(signal["id"], headers={"X-Region-Token": "nope"}).status_code == 403


def test_signals_stored_before_transcript_status_still_load(region):
    signal = _post(region, transcript="Old note")
    storage = main_module.storage
    records = storage._load_json(storage.signals_path)
    del records[0]["transcript_status"], records[0]["transcript_model"]
    storage._save_json(storage.signals_path, records)

    loaded = client.get(f"/signals/{signal['id']}")
    assert loaded.status_code == 200
    assert loaded.json()["transcript_status"] is None
    assert _retry(signal["id"]).status_code == 409
