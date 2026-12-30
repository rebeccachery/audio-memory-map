import pytest
import requests

from backend.services import stt


class FakeResponse:
    def __init__(self, body, status=200):
        self._body, self.status = body, status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(str(self.status))

    def json(self):
        return self._body


@pytest.fixture
def service(monkeypatch):
    """Answers in place of the ASR service, and records what it was sent."""
    monkeypatch.setenv("STT_PROVIDER", "polyflow")
    monkeypatch.setenv("POLYFLOW_ASR_URL", "http://asr:8000/")
    monkeypatch.setattr(stt, "_provider_cache", {})
    calls = []

    def answer(body, status=200):
        def post(url, **kwargs):
            calls.append((url, kwargs))
            return FakeResponse(body, status)

        monkeypatch.setattr(requests, "post", post)
        return calls

    return answer


BODY = {"text": " Nou bezwen dlo ", "language": "ht", "audio_seconds": 2.5, "model_version": "ht-v1", "track": "stable"}


def test_sends_the_contract_and_keeps_the_model_version(service):
    calls = service(BODY)
    result = stt.transcribe_audio(b"AUDIO", "clip.wav", "ht-HT")

    assert result == stt.TranscriptionResult(text="Nou bezwen dlo", duration_s=2.5, model="polyflow/ht-v1")
    url, sent = calls[0]
    assert url == "http://asr:8000/v1/transcribe"
    assert sent["files"] == {"file": ("clip.wav", b"AUDIO")}
    assert sent["data"] == {"language": "ht"}


@pytest.mark.parametrize("body, status", [
    ({**BODY, "text": "[stub:ht] 5 bytes", "model_version": "stub-v0"}, 200),
    ({**BODY, "text": "[stub:ht] 5 bytes"}, 200),
    ({"detail": "model not loaded"}, 503),
    ({"text": "no version"}, 200),
])
def test_stub_or_bad_answers_are_failures(service, body, status):
    service(body, status)
    assert stt.transcribe_audio(b"AUDIO", "clip.wav", "ht") == stt.TranscriptionResult(text="", failed=True)
