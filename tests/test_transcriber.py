"""Tests de transcriber.py: hotwords local (fix del eco), adaptador Deepgram y dispatch.

Ninguno toca la red ni carga modelos reales: se mockean WhisperModel, soundfile y urlopen.
"""

import io
import json
import os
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


# ── GPU / CPU: qué modelo se carga y dónde ───────────────────────────────────────

class _Loader:
    """Sustituye a WhisperModel: registra cada carga y falla donde se le diga.
    `fail_on` = dispositivos cuya carga lanza; `fail_probe` = la GPU carga, pero
    transcribir falla (el caso real de las librerías de CUDA ausentes)."""

    def __init__(self, fail_on=(), fail_probe=False):
        self.loads = []
        self._fail_on = fail_on
        self._fail_probe = fail_probe

    def __call__(self, name, device=None, compute_type=None):
        self.loads.append((name, device))
        if device in self._fail_on:
            raise RuntimeError(f"no se pudo cargar en {device}")
        loader = self

        class _Model:
            def transcribe(self, audio, language=None, beam_size=None, vad_filter=None,
                           hotwords=None, **kwargs):
                if device == "cuda" and loader._fail_probe:
                    raise RuntimeError("Library cublas64_12.dll is not found")
                return [_Seg("hola clase")], object()

        return _Model()


def _local(monkeypatch, loader, gpu, **kw):
    monkeypatch.setattr(transcriber, "FASTER_WHISPER_AVAILABLE", True)
    monkeypatch.setattr(transcriber, "WhisperModel", loader)
    monkeypatch.setattr(transcriber, "_cuda_available", lambda: gpu)
    monkeypatch.setattr(transcriber, "_add_nvidia_dll_dirs", lambda: None)
    return transcriber.LocalWhisperTranscriber(**kw)


def test_auto_con_gpu_usa_el_modelo_grande_turbo(monkeypatch):
    loader = _Loader()
    t = _local(monkeypatch, loader, gpu=True, model_size="auto", device="auto")
    assert (t.model_name, t.device) == ("large-v3-turbo", "cuda")
    assert loader.loads == [("large-v3-turbo", "cuda")]
    assert t.fallback_notice == ""
    assert t._beam == 5                              # en GPU el beam alto sí rinde


def test_auto_sin_gpu_usa_small_en_cpu_sin_avisos(monkeypatch):
    loader = _Loader()
    t = _local(monkeypatch, loader, gpu=False, model_size="auto", device="auto")
    assert (t.model_name, t.device) == ("small", "cpu")
    assert loader.loads == [("small", "cpu")]        # ni se intenta la GPU
    assert t.fallback_notice == ""                   # no había GPU que perder: sin aviso
    assert t._beam == 1


def test_gpu_que_carga_pero_no_transcribe_cae_a_cpu_y_avisa(monkeypatch, _audio):
    # Antes: el modelo cargaba en GPU, cada enunciado fallaba y la transcripción salía
    # vacía toda la clase sin ningún aviso.
    loader = _Loader(fail_probe=True)
    t = _local(monkeypatch, loader, gpu=True, model_size="auto", device="auto")
    assert (t.model_name, t.device) == ("small", "cpu")   # y NO el turbo en CPU (lento)
    assert loader.loads == [("large-v3-turbo", "cuda"), ("small", "cpu")]
    assert "tarjeta gráfica" in t.fallback_notice and "cublas64_12" in t.fallback_notice
    assert t.transcribe(_audio) == "hola clase"


def test_modelo_explicito_se_respeta_al_caer_a_cpu(monkeypatch):
    loader = _Loader(fail_on=("cuda",))
    t = _local(monkeypatch, loader, gpu=True, model_size="medium", device="auto")
    assert (t.model_name, t.device) == ("medium", "cpu")
    assert t.fallback_notice != ""


def test_device_cpu_no_toca_la_gpu(monkeypatch):
    loader = _Loader()
    t = _local(monkeypatch, loader, gpu=True, model_size="auto", device="cpu")
    assert loader.loads == [("small", "cpu")]
    assert t.fallback_notice == ""


def test_device_cuda_se_intenta_aunque_no_se_detecte(monkeypatch):
    loader = _Loader(fail_on=("cuda",))
    t = _local(monkeypatch, loader, gpu=False, model_size="auto", device="cuda")
    assert loader.loads == [("large-v3-turbo", "cuda"), ("small", "cpu")]
    assert t.device == "cpu" and t.fallback_notice != ""


def test_si_nada_carga_el_error_es_legible(monkeypatch):
    with pytest.raises(transcriber.TranscriberError, match="No se pudo cargar"):
        _local(monkeypatch, _Loader(fail_on=("cuda", "cpu")), gpu=True)


def test_la_gpu_se_detecta_con_ctranslate2_no_con_torch(monkeypatch):
    import ctranslate2
    monkeypatch.setattr(ctranslate2, "get_cuda_device_count", lambda: 1)
    assert transcriber._cuda_available() is True
    monkeypatch.setattr(ctranslate2, "get_cuda_device_count", lambda: 0)
    assert transcriber._cuda_available() is False


def test_las_dll_de_nvidia_instaladas_por_pip_se_hacen_visibles(tmp_path, monkeypatch):
    import types
    for lib in ("cublas", "cudnn"):
        (tmp_path / "nvidia" / lib / "bin").mkdir(parents=True)
    (tmp_path / "nvidia" / "sin_bin").mkdir()
    spec = types.SimpleNamespace(submodule_search_locations=[str(tmp_path / "nvidia")])
    monkeypatch.setattr(transcriber.importlib.util, "find_spec", lambda name: spec)
    monkeypatch.setattr(transcriber, "_nvidia_dirs_added", False)
    added = []
    monkeypatch.setattr(transcriber.os, "add_dll_directory", added.append, raising=False)
    monkeypatch.setenv("PATH", "C:\\Windows")
    transcriber._add_nvidia_dll_dirs()
    assert [os.path.basename(os.path.dirname(d)) for d in added] == ["cublas", "cudnn"]
    assert all(d in os.environ["PATH"] for d in added)
    transcriber._add_nvidia_dll_dirs()               # idempotente: no se duplica
    assert len(added) == 2
