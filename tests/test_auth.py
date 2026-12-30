"""Consolidated auth behavior for every write endpoint (P0-10's own table):

| Endpoint         | no header | wrong credential | valid credential |
|------------------|-----------|-------------------|-------------------|
| POST /signals    | 401       | 403               | 201               |
| POST /sync/batch | 401       | 403               | 200               |
| POST /regions    | 401       | 403               | 201               |

All GET endpoints stay public regardless.
"""
import io
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)


def _region_payload(**overrides):
    payload = {"name": f"Auth Test Region {uuid.uuid4()}", "min_lat": 0, "max_lat": 1, "min_lon": 0, "max_lon": 1}
    payload.update(overrides)
    return payload


def _post_signal(region_id, token):
    headers = {"X-Region-Token": token} if token is not None else {}
    return client.post(
        "/signals",
        data={"region_id": region_id, "type": "need", "lat": "18.5", "lon": "-72.5"},
        files={"audio": ("clip.wav", io.BytesIO(b"RIFF"), "audio/wav")},
        headers=headers,
    )


def _post_sync_batch(region_id, token):
    headers = {"X-Region-Token": token} if token is not None else {}
    return client.post(
        "/sync/batch",
        data={
            "region_id": region_id,
            "client_id": "device-auth-test",
            "items": json.dumps([{"local_id": "a", "type": "need", "lat": 18.5, "lon": -72.5}]),
        },
        files={"audio_a": ("a.wav", io.BytesIO(b"RIFF"), "audio/wav")},
        headers=headers,
    )


def _post_region(admin_key_header):
    headers = {"X-Admin-Key": admin_key_header} if admin_key_header is not None else {}
    return client.post("/regions", json=_region_payload(), headers=headers)


# --- POST /signals ---

def test_signals_no_token_returns_401(region):
    assert _post_signal(region, None).status_code == 401


def test_signals_wrong_token_returns_403(region):
    assert _post_signal(region, "wrong-token").status_code == 403


def test_signals_valid_token_returns_201(region):
    response = _post_signal(region, "tok")
    assert response.status_code == 201, response.text


def test_signals_unknown_region_never_leaks_via_422():
    # An unknown region can never have a matching token, so this must read
    # as "unauthorized", not "not found" — otherwise probing region IDs
    # without credentials would work.
    response = _post_signal(str(uuid.uuid4()), "any-token")
    assert response.status_code == 403


# --- POST /sync/batch ---

def test_sync_batch_no_token_returns_401(region):
    assert _post_sync_batch(region, None).status_code == 401


def test_sync_batch_wrong_token_returns_403(region):
    assert _post_sync_batch(region, "wrong-token").status_code == 403


def test_sync_batch_valid_token_returns_200(region):
    response = _post_sync_batch(region, "tok")
    assert response.status_code == 200, response.text
    assert response.json()["results"][0]["status"] == "created"


# --- POST /regions ---

def test_regions_admin_key_not_configured_returns_500(monkeypatch):
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)
    assert _post_region("anything").status_code == 500


def test_regions_no_admin_key_returns_401(admin_key):
    assert _post_region(None).status_code == 401


def test_regions_wrong_admin_key_returns_403(admin_key):
    assert _post_region("wrong-key").status_code == 403


def test_regions_valid_admin_key_returns_201(admin_key):
    response = _post_region(admin_key)
    assert response.status_code == 201, response.text


# --- GET endpoints require no auth at all ---

@pytest.mark.parametrize("path", ["/signals", "/regions"])
def test_get_list_endpoints_require_no_auth(path):
    assert client.get(path).status_code == 200


def test_get_signal_by_id_requires_no_auth(region):
    created = _post_signal(region, "tok").json()
    assert client.get(f"/signals/{created['id']}").status_code == 200


def test_get_region_by_id_requires_no_auth(admin_key):
    created = _post_region(admin_key).json()
    region_id = created["region"]["id"]
    assert client.get(f"/regions/{region_id}").status_code == 200
