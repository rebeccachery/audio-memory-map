import io
import logging
import os
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class TranscriptionResult:
    text: str
    # Set only when the provider detected the language itself, not when it was
    # told which one to use.
    language: Optional[str] = None
    duration_s: Optional[float] = None
    # Which model wrote the text, so its quality can be looked up later.
    model: Optional[str] = None
    # True when transcription didn't run to completion. A clip with no speech
    # is a success with empty text.
    failed: bool = False


def normalize_language(language: Optional[str]) -> Optional[str]:
    """Turn a region's default_language into a hint ("ht-HT" -> "ht").
    None, "" and "auto" mean: let the model detect it."""
    code = (language or "").strip().lower().replace("_", "-").split("-")[0]
    return None if code in ("", "auto") else code


class BaseSTTProvider:
    def transcribe(self, audio_bytes: bytes, filename: str, language: Optional[str] = None) -> TranscriptionResult:
        raise NotImplementedError


class LocalWhisperProvider(BaseSTTProvider):
    """Local transcription via faster-whisper (CTranslate2) — no network
    call, no PyTorch dependency. The model is loaded once per process and
    reused; loading it per-request would be far too slow.
    """

    def __init__(self):
        from faster_whisper import WhisperModel  # optional dependency

        self._model_name = os.getenv("WHISPER_MODEL", "base")
        self._model = WhisperModel(self._model_name)

    def transcribe(self, audio_bytes: bytes, filename: str, language: Optional[str] = None) -> TranscriptionResult:
        segments, info = self._model.transcribe(io.BytesIO(audio_bytes), language=language)
        text = " ".join(segment.text.strip() for segment in segments).strip()
        return TranscriptionResult(
            text=text,
            language=None if language else info.language,
            duration_s=info.duration,
            model=f"faster-whisper/{self._model_name}",
        )


class OpenAISTTProvider(BaseSTTProvider):
    """Transcription via the OpenAI API. Requires network connectivity and
    OPENAI_API_KEY — the wrong tradeoff for field use, but useful when this
    app runs on a connected server (e.g. a coordinator's dashboard).

    The language hint is not sent: Haitian Creole isn't on OpenAI's list of
    supported languages, so the API may reject "ht" outright.
    """

    def __init__(self):
        from openai import OpenAI  # optional dependency

        self._client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])

    def transcribe(self, audio_bytes: bytes, filename: str, language: Optional[str] = None) -> TranscriptionResult:
        content_type = "audio/wav" if filename.endswith(".wav") else "application/octet-stream"
        response = self._client.audio.transcriptions.create(
            model="whisper-1",
            file=(filename, audio_bytes, content_type),
            response_format="verbose_json",
        )
        return TranscriptionResult(
            text=response.text.strip(),
            language=response.language,
            duration_s=response.duration,
            model="openai/whisper-1",
        )


class PolyflowProvider(BaseSTTProvider):
    """Transcription via a polyflow-inference ASR service. This is the same
    POST /v1/transcribe contract that `polyflow-eval evaluate --model http`
    scores, so the model a signal names in transcript_model is one whose
    accuracy can be measured.

    With no language hint the service uses its own default ("ht"); it does
    not detect languages.
    """

    def __init__(self):
        self._url = os.environ["POLYFLOW_ASR_URL"].rstrip("/") + "/v1/transcribe"
        self._timeout = float(os.getenv("POLYFLOW_ASR_TIMEOUT", "120"))

    def transcribe(self, audio_bytes: bytes, filename: str, language: Optional[str] = None) -> TranscriptionResult:
        import requests

        response = requests.post(
            self._url,
            files={"file": (filename, audio_bytes)},
            data={"language": language} if language else {},
            timeout=self._timeout,
        )
        response.raise_for_status()
        body = response.json()
        version = body["model_version"]
        if version.startswith("stub") or body["text"].startswith("[stub:"):
            # The service's default backend returns placeholder text, which
            # must never be stored as what somebody said.
            raise RuntimeError(f"{self._url} is running a stub model ({version})")
        return TranscriptionResult(
            text=body["text"].strip(),
            duration_s=body.get("audio_seconds"),
            model=f"polyflow/{version}",
        )


_PROVIDERS = {
    "local": LocalWhisperProvider,
    "openai": OpenAISTTProvider,
    "polyflow": PolyflowProvider,
}
_provider_cache: dict = {}


def _get_provider() -> BaseSTTProvider:
    name = os.getenv("STT_PROVIDER", "local").lower()
    if name not in _provider_cache:
        provider_cls = _PROVIDERS.get(name, LocalWhisperProvider)
        _provider_cache[name] = provider_cls()
    return _provider_cache[name]


def transcribe_audio(audio_bytes: bytes, filename: str, language: Optional[str] = None) -> TranscriptionResult:
    """Never raises: any failure (missing optional dependency, unreadable
    audio, API error, misconfiguration) is logged and returned as an empty
    transcript with failed=True, rather than breaking signal creation.
    """
    try:
        provider = _get_provider()
        return provider.transcribe(audio_bytes, filename, normalize_language(language))
    except Exception:
        logger.exception("Speech-to-text failed (STT_PROVIDER=%s)", os.getenv("STT_PROVIDER", "local"))
        return TranscriptionResult(text="", failed=True)
