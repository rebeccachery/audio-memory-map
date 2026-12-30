"""CloudStorage against a real Postgres + PostGIS (RUN_DB_INTEGRATION=1)."""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.db import migrate as migrate_module
from backend.models import RegionCreate, RegionResponse, SignalCreate, SignalResponse, TranscriptStatus
from backend.storage import CloudStorage

pytestmark = pytest.mark.integration


@pytest.fixture
def cloud(tmp_path):
    if os.getenv("RUN_DB_INTEGRATION") != "1":
        pytest.skip("Set RUN_DB_INTEGRATION=1 with Docker Postgres running")
    migrate_module.run_migrations()
    return CloudStorage()


@pytest.fixture
def region_id(cloud):
    region = RegionCreate(name="Test", min_lat=18, max_lat=19, min_lon=-73, max_lon=-72, default_language="ht")
    return cloud.save_region(RegionResponse.from_create(region).model_dump(), "tok")["id"]


def _signal(region_id, client_id=None, local_id=None, **kwargs):
    payload = SignalCreate(
        region_id=region_id, type="need", lat=18.5, lon=-72.5,
        client_id=client_id, local_id=local_id, categories=["water"],
    )
    return SignalResponse.from_create(payload, audio_ref="a.wav", **kwargs).model_dump()


def test_signal_roundtrip_and_filters(cloud, region_id):
    saved = cloud.save_signal(_signal(region_id, transcript_status=TranscriptStatus.FAILED))
    loaded = SignalResponse(**cloud.get_signal(saved["id"]))
    assert loaded.transcript_status == TranscriptStatus.FAILED
    assert loaded.categories == ["water"]

    box = {"region_id": region_id, "min_lon": -72.6, "max_lon": -72.4}
    assert len(cloud.list_signals(min_lat=18.4, max_lat=18.6, **box)) == 1
    assert cloud.list_signals(min_lat=18.6, max_lat=18.8, **box) == []


def test_concurrent_retries_store_one_row_and_all_get_its_id(cloud, region_id):
    client_id = str(uuid.uuid4())
    with ThreadPoolExecutor(8) as pool:
        stored = list(pool.map(lambda _: cloud.save_signal(_signal(region_id, client_id, "a")), range(16)))

    assert len(cloud.list_signals(region_id=region_id)) == 1
    assert {str(record["id"]) for record in stored} == {str(cloud.list_signals(region_id=region_id)[0]["id"])}


def test_update_transcript(cloud, region_id):
    saved = cloud.save_signal(_signal(region_id, transcript_status=TranscriptStatus.FAILED))
    updated = cloud.update_transcript(saved["id"], {
        "transcript_original": "Nou bezwen dlo", "transcript_status": TranscriptStatus.TRANSCRIBED,
        "transcript_model": "m", "lat": 0,
    })
    assert updated["transcript_original"] == "Nou bezwen dlo"
    assert updated["transcript_status"] == "transcribed"
    assert updated["lat"] == 18.5
    assert cloud.update_transcript(str(uuid.uuid4()), {"transcript_original": "x"}) is None
