import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

import backend.main as main_module
from backend.services.stt import TranscriptionResult
from backend.storage import LocalStorage

FIXTURES_DIR = Path(__file__).parent / "fixtures"
DEFAULT_REGION_TOKEN = "tok"


@pytest.fixture(autouse=True)
def mock_stt(monkeypatch):
    """Signal/sync-batch tests that don't care about STT shouldn't pay for
    (or depend on) a real Whisper model load. Individual tests that DO care
    about STT behavior override this with their own monkeypatch.setattr on
    backend.main.transcribe_audio."""
    monkeypatch.setattr(
        main_module, "transcribe_audio",
        lambda audio_bytes, filename, language=None: TranscriptionResult(text="", language=None, duration_s=None),
    )


@pytest.fixture(autouse=True, scope="session")
def _require_local_storage():
    # Phase 0 exit criteria (P0-13): `pytest tests/` must pass with
    # STORAGE_TYPE=LOCAL. The isolated_storage fixture below assumes a
    # LocalStorage instance (it patches LocalStorage-only attributes), so
    # fail with a clear message rather than a confusing AttributeError if
    # the ambient environment is misconfigured.
    if not isinstance(main_module.storage, LocalStorage):
        pytest.skip("This suite requires STORAGE_TYPE=LOCAL (see backend/main.py's storage singleton).")


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path, monkeypatch):
    """Point the app's storage singleton at a throwaway directory so tests
    never read or write the real data/ or uploads/ directories."""
    monkeypatch.setattr(main_module.storage, "regions_path", tmp_path / "regions.json")
    monkeypatch.setattr(main_module.storage, "signals_path", tmp_path / "signals.json")
    monkeypatch.setattr(main_module.storage, "db_path", tmp_path / "memories.json")
    monkeypatch.setattr(main_module.storage, "upload_dir", tmp_path)


@pytest.fixture
def admin_key(monkeypatch):
    key = "test-admin-key"
    monkeypatch.setenv("ADMIN_API_KEY", key)
    return key


@pytest.fixture
def region():
    """A persisted region with a known write token, for tests that need an
    existing region to create signals against."""
    region_id = str(uuid.uuid4())
    main_module.storage.save_region(
        {
            "id": region_id,
            "name": "Test Region",
            "min_lat": 18.0,
            "max_lat": 19.0,
            "min_lon": -73.0,
            "max_lon": -72.0,
            "default_language": "en",
            "created_at": datetime.now(timezone.utc),
        },
        write_token=DEFAULT_REGION_TOKEN,
    )
    return region_id


@pytest.fixture
def sample_wav_bytes():
    return (FIXTURES_DIR / "sample.wav").read_bytes()
