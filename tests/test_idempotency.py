"""A report that is sent more than once must be stored once, and every answer
must name the signal that was actually stored."""

import io
import json
import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

import backend.main as main_module
from backend.main import app

client = TestClient(app)


def _post(region_id, client_id="device-1", local_id="a"):
    return client.post(
        "/signals",
        data={
            "region_id": region_id, "type": "need", "lat": "18.5", "lon": "-72.5",
            "client_id": client_id, "local_id": local_id,
        },
        files={"audio": ("clip.wav", io.BytesIO(b"RIFF"), "audio/wav")},
        headers={"X-Region-Token": "tok"},
    )


def _sync(region_id, client_id="device-1", local_id="a"):
    items = [{"local_id": local_id, "type": "need", "lat": 18.5, "lon": -72.5}]
    response = client.post(
        "/sync/batch",
        data={"region_id": region_id, "client_id": client_id, "items": json.dumps(items)},
        files={f"audio_{local_id}": ("clip.wav", io.BytesIO(b"RIFF"), "audio/wav")},
        headers={"X-Region-Token": "tok"},
    )
    assert response.status_code == 200, response.text
    return response.json()["results"][0]


def _second_region():
    region_id = str(uuid.uuid4())
    region = {
        "id": region_id, "name": "Other", "min_lat": 18.0, "max_lat": 19.0,
        "min_lon": -73.0, "max_lon": -72.0, "default_language": "en",
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    main_module.storage.save_region(region, write_token="tok")
    return region_id


def _hide_existing_once(monkeypatch):
    """Make the first lookup miss, as when a concurrent retry is stored right
    after the endpoint's own duplicate check."""
    real = main_module.storage.get_signal_by_client_local
    calls = []

    def lookup(client_id, local_id):
        calls.append(1)
        return None if len(calls) == 1 else real(client_id, local_id)

    monkeypatch.setattr(main_module.storage, "get_signal_by_client_local", lookup)


def test_repeated_post_returns_the_stored_signal(region):
    first = _post(region)
    second = _post(region)

    assert first.status_code == 201, first.text
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert len(main_module.storage.list_signals()) == 1


def test_repeated_post_does_not_store_audio_again(region):
    _post(region)
    before = len(list(main_module.storage.upload_dir.glob("*.wav")))
    _post(region)
    assert len(list(main_module.storage.upload_dir.glob("*.wav"))) == before


def test_posts_without_client_ids_are_never_merged(region):
    for _ in range(2):
        response = client.post(
            "/signals",
            data={"region_id": region, "type": "need", "lat": "18.5", "lon": "-72.5"},
            files={"audio": ("clip.wav", io.BytesIO(b"RIFF"), "audio/wav")},
            headers={"X-Region-Token": "tok"},
        )
        assert response.status_code == 201
    assert len(main_module.storage.list_signals()) == 2


def test_post_race_returns_the_stored_signal(region, monkeypatch):
    first = _post(region).json()
    _hide_existing_once(monkeypatch)
    second = _post(region)
    assert second.status_code == 200
    assert second.json()["id"] == first["id"]


def test_sync_race_reports_duplicate_with_the_stored_id(region, monkeypatch):
    first = _sync(region)
    _hide_existing_once(monkeypatch)
    second = _sync(region)
    assert second["status"] == "duplicate"
    assert second["signal_id"] == first["signal_id"]
    assert main_module.storage.get_signal(second["signal_id"]) is not None


def test_sync_after_post_is_a_duplicate(region):
    posted = _post(region).json()
    assert _sync(region) == {
        "local_id": "a", "status": "duplicate", "signal_id": posted["id"], "error": None,
    }


def test_ids_reused_in_another_region_are_reported_not_swallowed(region):
    _post(region)
    other = _second_region()

    assert _post(other).status_code == 409
    result = _sync(other)
    assert result["status"] == "error"
    assert "another region" in result["error"]


def test_local_storage_keeps_every_concurrent_save(region):
    def save(i):
        main_module.storage.save_signal(
            {"id": str(uuid.uuid4()), "region_id": region, "client_id": "d", "local_id": str(i % 20)}
        )

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(save, range(60)))

    stored = main_module.storage._load_json(main_module.storage.signals_path)
    assert sorted(int(r["local_id"]) for r in stored) == list(range(20))
