import os
from pathlib import Path

import pytest

from backend.services.stt import BaseSTTProvider, TranscriptionResult, transcribe_audio

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_transcribe_audio_never_raises_on_broken_provider(monkeypatch):
    class BrokenProvider(BaseSTTProvider):
        def transcribe(self, audio_bytes, filename, language=None):
            raise RuntimeError("simulated provider failure")

    monkeypatch.setattr("backend.services.stt._get_provider", lambda: BrokenProvider())

    result = transcribe_audio(b"whatever", "clip.wav")

    assert result == TranscriptionResult(text="", failed=True)


def test_transcribe_audio_never_raises_on_missing_dependency(monkeypatch):
    # Simulates STT_PROVIDER=local with faster-whisper not installed.
    def _raise_import_error():
        raise ImportError("No module named 'faster_whisper'")

    monkeypatch.setattr("backend.services.stt._get_provider", _raise_import_error)

    result = transcribe_audio(b"whatever", "clip.wav")

    assert result.text == ""
    assert result.failed


@pytest.mark.stt
def test_real_local_whisper_transcribes_speech_fixture(monkeypatch):
    if os.getenv("RUN_STT_INTEGRATION") != "1":
        pytest.skip("Set RUN_STT_INTEGRATION=1 to run real Whisper transcription (downloads a model)")

    monkeypatch.setenv("STT_PROVIDER", "local")
    from backend.services import stt
    stt._provider_cache.clear()

    audio_bytes = (FIXTURES_DIR / "sample_speech.wav").read_bytes()
    result = transcribe_audio(audio_bytes, "sample_speech.wav")

    assert result.text, "expected a non-empty transcript for real speech audio"
    assert result.language == "en"
    assert result.duration_s and result.duration_s > 0
