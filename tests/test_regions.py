import uuid

from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)


def _region_payload(**overrides):
    payload = {
        "name": f"Test Region {uuid.uuid4()}",
        "min_lat": 18.4,
        "max_lat": 18.6,
        "min_lon": -72.4,
        "max_lon": -72.2,
    }
    payload.update(overrides)
    return payload


def test_create_region_returns_token_once_and_hides_hash_everywhere(admin_key):
    response = client.post(
        "/regions",
        json=_region_payload(),
        headers={"X-Admin-Key": admin_key},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["write_token"]
    assert "write_token_hash" not in body["region"]
    region_id = body["region"]["id"]

    get_response = client.get(f"/regions/{region_id}")
    assert get_response.status_code == 200
    assert "write_token_hash" not in get_response.json()

    list_response = client.get("/regions")
    assert list_response.status_code == 200
    assert any(r["id"] == region_id for r in list_response.json())
    assert all("write_token_hash" not in r for r in list_response.json())


def test_get_region_missing_returns_404():
    response = client.get(f"/regions/{uuid.uuid4()}")
    assert response.status_code == 404


def test_create_region_rejects_invalid_bbox_with_422(admin_key):
    response = client.post(
        "/regions",
        json=_region_payload(min_lat=18.6, max_lat=18.4),
        headers={"X-Admin-Key": admin_key},
    )
    assert response.status_code == 422
