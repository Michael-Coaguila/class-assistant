"""Tests de transcriber.py: hotwords local (fix del eco), adaptador Deepgram y dispatch.

Ninguno toca la red ni carga modelos reales: se mockean WhisperModel, soundfile y urlopen.
"""

import io
import json
import urllib.error

import pytest

from class_assistant import transcriber


# ── Local: hotwords en lugar de initial_prompt (fix del eco del tema) ────────────
class _Seg:
    def __init__(self, text, no_speech_prob=0.0):
        self.text = text
        self.no_speech_prob = no_speech_prob


class _FakeModelHotwords:
    """Modelo cuyo transcribe ACEPTA hotwords (faster-whisper >= 1.0)."""
    last_kwargs = None

    def __init__(self, *a, **k):
        pass

    def transcribe(self, audio, language=None, beam_size=None, vad_filter=None,
                   condition_on_previous_text=None, temperature=None,
                   no_speech_threshold=None, log_prob_threshold=None,
                   compression_ratio_threshold=None, hotwords=None):
        _FakeModelHotwords.last_kwargs = dict(
            language=language, hotwords=hotwords, beam_size=beam_size)
        return [_Seg("hola clase")], object()


class _FakeModelNoHotwords:
    """Modelo antiguo: su transcribe NO tiene el parámetro hotwords."""
    last_kwargs = None

    def __init__(self, *a, **k):
        pass

    def transcribe(self, audio, language=None, beam_size=None, **kwargs):
        _FakeModelNoHotwords.last_kwargs = dict(language=language, kwargs=dict(kwargs))
        return [_Seg("hola clase")], object()


@pytest.fixture
def _audio():
    import numpy as np
    return np.zeros(16000, dtype="float32") + 0.1


def test_local_uses_hotwords_never_initial_prompt(monkeypatch, _audio):
    monkeypatch.setattr(transcriber, "FASTER_WHISPER_AVAILABLE", True)
    monkeypatch.setattr(transcriber, "WhisperModel", _FakeModelHotwords)
    t = transcriber.LocalWhisperTranscriber(device="cpu", vocab="TCP, VLSM, subnetting")
    assert t._supports_hotwords is True
    out = t.transcribe(_audio)
    assert out == "hola clase"
    kw = _FakeModelHotwords.last_kwargs
    assert kw["hotwords"] == "TCP, VLSM, subnetting"   # el vocabulario va como hotwords
    assert "initial_prompt" not in kw                   # NUNCA como initial_prompt (era el bug)


def test_local_without_vocab_sends_no_hotwords(monkeypatch, _audio):
    monkeypatch.setattr(transcriber, "FASTER_WHISPER_AVAILABLE", True)
    monkeypatch.setattr(transcriber, "WhisperModel", _FakeModelHotwords)
    t = transcriber.LocalWhisperTranscriber(device="cpu", vocab="")
    t.transcribe(_audio)
    assert _FakeModelHotwords.last_kwargs["hotwords"] is None


def test_local_degrades_when_hotwords_unsupported(monkeypatch, _audio):
    monkeypatch.setattr(transcriber, "FASTER_WHISPER_AVAILABLE", True)
    monkeypatch.setattr(transcriber, "WhisperModel", _FakeModelNoHotwords)
    t = transcriber.LocalWhisperTranscriber(device="cpu", vocab="TCP, VLSM")
    assert t._supports_hotwords is False
    out = t.transcribe(_audio)
    assert out == "hola clase"
    # Sin soporte de hotwords NO se cae a initial_prompt (que reintroduciría el eco).
    assert "hotwords" not in _FakeModelNoHotwords.last_kwargs["kwargs"]
    assert "initial_prompt" not in _FakeModelNoHotwords.last_kwargs["kwargs"]


# ── Deepgram: construcción de la petición, parseo y manejo de errores ────────────
class _FakeResp:
    def __init__(self, payload):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeSF:
    @staticmethod
    def write(buf, audio, sr, format=None, subtype=None):
        buf.write(b"RIFFfake")


def _deepgram(monkeypatch, **over):
    monkeypatch.setattr(transcriber, "SOUNDFILE_AVAILABLE", True)
    monkeypatch.setattr(transcriber, "sf", _FakeSF)
    kw = dict(api_key="secret", model="nova-3", language="es",
              keywords="TCP, subnetting")
    kw.update(over)
    return transcriber.DeepgramTranscriber(**kw)


def test_deepgram_url_has_model_language_and_keyterms(monkeypatch):
    dg = _deepgram(monkeypatch)
    url = dg._url()
    assert url.startswith("https://api.deepgram.com/v1/listen?")
    assert "model=nova-3" in url
    assert "language=es" in url
    assert "smart_format=true" in url and "punctuate=true" in url
    assert url.count("keyterm=") == 2           # un keyterm por término
    assert "keyterm=TCP" in url and "keyterm=subnetting" in url


def test_deepgram_parses_transcript(monkeypatch, _audio):
    dg = _deepgram(monkeypatch)
    payload = {"results": {"channels": [{"alternatives": [
        {"transcript": "una IP tiene 32 bits"}]}]}}
    monkeypatch.setattr(transcriber.urllib.request, "urlopen",
                        lambda req, timeout=None: _FakeResp(payload))
    assert dg.transcribe(_audio) == "una IP tiene 32 bits"


def test_deepgram_empty_alternatives_returns_empty(monkeypatch, _audio):
    dg = _deepgram(monkeypatch)
    monkeypatch.setattr(transcriber.urllib.request, "urlopen",
                        lambda req, timeout=None: _FakeResp({"results": {"channels": [{}]}}))
    assert dg.transcribe(_audio) == ""


def test_deepgram_401_raises_but_429_skips(monkeypatch, _audio):
    dg = _deepgram(monkeypatch)

    def boom(code):
        def _f(req, timeout=None):
            raise urllib.error.HTTPError("http://x", code, "err", {}, io.BytesIO(b"nope"))
        return _f

    monkeypatch.setattr(transcriber.urllib.request, "urlopen", boom(401))
    with pytest.raises(transcriber.TranscriberError):
        dg.transcribe(_audio)                    # clave inválida → error claro, no silencio

    monkeypatch.setattr(transcriber.urllib.request, "urlopen", boom(429))
    assert dg.transcribe(_audio) == ""           # rate limit → saltar este enunciado


def test_deepgram_requires_api_key(monkeypatch):
    monkeypatch.setattr(transcriber, "SOUNDFILE_AVAILABLE", True)
    monkeypatch.setattr(transcriber, "sf", _FakeSF)
    with pytest.raises(transcriber.TranscriberError):
        transcriber.DeepgramTranscriber(api_key="")


# ── make_transcriber: dispatch por backend y proveedor ───────────────────────────
def test_make_transcriber_local(monkeypatch):
    monkeypatch.setattr(transcriber, "FASTER_WHISPER_AVAILABLE", True)
    monkeypatch.setattr(transcriber, "WhisperModel", _FakeModelHotwords)
    s = {"stt_backend": "local", "stt_model": "small", "stt_device": "cpu",
         "stt_language": "es"}
    t = transcriber.make_transcriber(s, vocab="TCP")
    assert isinstance(t, transcriber.LocalWhisperTranscriber)
    assert t._vocab == "TCP"


def test_make_transcriber_cloud_openai_default(monkeypatch):
    monkeypatch.setattr(transcriber, "SOUNDFILE_AVAILABLE", True)
    s = {"stt_backend": "cloud", "stt_cloud_provider": "openai",
         "stt_cloud_base_url": "https://api.groq.com/openai/v1",
         "stt_cloud_api_key": "k", "stt_cloud_model": "whisper-large-v3"}
    t = transcriber.make_transcriber(s, vocab="TCP")
    assert isinstance(t, transcriber.CloudTranscriber)
    assert t._prompt == "TCP"                    # el vocabulario va como prompt


def test_make_transcriber_cloud_deepgram(monkeypatch):
    monkeypatch.setattr(transcriber, "SOUNDFILE_AVAILABLE", True)
    monkeypatch.setattr(transcriber, "sf", _FakeSF)
    s = {"stt_backend": "cloud", "stt_cloud_provider": "deepgram",
         "stt_cloud_api_key": "k", "stt_cloud_model": "nova-3"}
    t = transcriber.make_transcriber(s, vocab="TCP, VLSM")
    assert isinstance(t, transcriber.DeepgramTranscriber)
    assert t._keywords == ["TCP", "VLSM"]        # el vocabulario va como keyterms


def test_make_transcriber_deepgram_ignores_stale_openai_model(monkeypatch):
    # stt_cloud_model comparte clave con OpenAI: un "whisper-1" heredado (o el default)
    # NO debe enviarse a Deepgram (daría 400 permanente) → caer a nova-3.
    monkeypatch.setattr(transcriber, "SOUNDFILE_AVAILABLE", True)
    monkeypatch.setattr(transcriber, "sf", _FakeSF)
    for stale in ("whisper-1", "gpt-4o-transcribe", "", "distil-large-v3"):
        s = {"stt_backend": "cloud", "stt_cloud_provider": "deepgram",
             "stt_cloud_api_key": "k", "stt_cloud_model": stale}
        t = transcriber.make_transcriber(s)
        assert t._model == "nova-3", stale
    # Un modelo válido de Deepgram se respeta.
    s = {"stt_backend": "cloud", "stt_cloud_provider": "deepgram",
         "stt_cloud_api_key": "k", "stt_cloud_model": "nova-2"}
    assert transcriber.make_transcriber(s)._model == "nova-2"
