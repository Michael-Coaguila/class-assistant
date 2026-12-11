"""
transcriber.py — Transcripción intercambiable: local (faster-whisper) o nube (API).

Interfaz mínima común: `transcribe(audio_float32_16k_mono) -> str`. El resto de la app
no sabe qué backend hay detrás. `make_transcriber(settings)` elige según `stt_backend`:

  · local → LocalWhisperTranscriber (CTranslate2, CPU/GPU). Gratis y privado. Con
            una GPU NVIDIA y sus librerías de CUDA usa el modelo grande-turbo; sin
            ella, `small` en CPU (puede no alcanzar el tiempo real con voz continua).
  · cloud → CloudTranscriber, endpoint compatible con OpenAI (/audio/transcriptions):
            rápido y preciso sin GPU; el audio del enunciado viaja al proveedor.
"""

import importlib.util
import inspect
import io
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request

import numpy as np

try:
    from faster_whisper import WhisperModel
    FASTER_WHISPER_AVAILABLE = True
except ImportError:
    FASTER_WHISPER_AVAILABLE = False

try:
    import soundfile as sf
    SOUNDFILE_AVAILABLE = True
except ImportError:
    SOUNDFILE_AVAILABLE = False

_log = logging.getLogger(__name__)


class TranscriberError(Exception):
    pass


# Modelo según el dispositivo cuando el ajuste es "auto". En GPU el grande-turbo es a
# la vez más preciso y más rápido que `small` en CPU; en CPU tarda ~2,4x más que
# `small` (medido: 8,1 s frente a 3,4 s por 17 s de audio) y la clase en vivo no
# puede esperar eso.
AUTO_MODEL = "auto"
_GPU_MODEL = "large-v3-turbo"
_CPU_MODEL = "small"

_nvidia_dirs_added = False


def _add_nvidia_dll_dirs():
    """Hace visibles las DLL de CUDA instaladas por pip (nvidia-cublas-cu12,
    nvidia-cudnn-cu12): viven en site-packages/nvidia/*/bin, fuera de la ruta de
    búsqueda de Windows, y ctranslate2 las carga por nombre al transcribir."""
    global _nvidia_dirs_added
    if _nvidia_dirs_added:
        return
    _nvidia_dirs_added = True
    try:
        spec = importlib.util.find_spec("nvidia")
    except (ImportError, ValueError):
        spec = None
    for base in (spec.submodule_search_locations if spec else None) or []:
        for sub in sorted(os.listdir(base)):
            bin_dir = os.path.join(base, sub, "bin")
            if os.path.isdir(bin_dir):
                os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
                try:
                    os.add_dll_directory(bin_dir)
                except OSError:
                    pass


def _cuda_available() -> bool:
    """¿Hay una GPU que CTranslate2 pueda usar? Se le pregunta a ctranslate2, que es
    quien transcribe — antes se le preguntaba a torch, y con el torch solo-CPU del
    proyecto la respuesta era siempre "no" aunque hubiera una NVIDIA libre."""
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def _probe(model):
    """Transcribe medio segundo de silencio. Cargar el modelo NO prueba que la GPU
    sirva: las librerías de CUDA se cargan al transcribir, y si faltan cada enunciado
    fallaría (antes: transcripción vacía en silencio toda la clase)."""
    segments, _info = model.transcribe(np.zeros(8000, dtype=np.float32), language="es",
                                       beam_size=1, vad_filter=False)
    list(segments)


# ── Local (faster-whisper) ──────────────────────────────────────────────────────
class LocalWhisperTranscriber:
    def __init__(self, model_size=AUTO_MODEL, device="auto", compute_type=None,
                 language="es", vocab=""):
        if not FASTER_WHISPER_AVAILABLE:
            raise TranscriberError("faster-whisper no está instalado.")
        self._language = language
        # Vocabulario del curso como HOTWORDS, NO como initial_prompt: sesga el
        # reconocimiento sin reinyectar el texto en la salida. initial_prompt hacía que
        # el TEMA se "dijera" en los silencios (el decoder regurgita el prompt).
        self._vocab = (vocab or "").strip() or None
        # Aviso para la UI si se quería GPU y se acabó en CPU ("" = todo como se pidió).
        self.fallback_notice = ""
        self._device, self._compute_type, self._model_name, self._model = self._load(
            (model_size or AUTO_MODEL).strip(), device, compute_type)
        try:
            self._supports_hotwords = (
                "hotwords" in inspect.signature(self._model.transcribe).parameters)
        except (TypeError, ValueError):
            self._supports_hotwords = False
        # En CPU, beam_size alto no alcanza el tiempo real con voz continua y provoca
        # descartes de audio (→ palabras incoherentes). En GPU sí rinde, así que ahí
        # subimos la precisión. Mantener al día la transcripción importa más que el beam.
        self._beam = 5 if self._device == "cuda" else 1
        _log.info("STT local: %s en %s (%s), beam=%d, hotwords=%s",
                  self._model_name, self._device, self._compute_type, self._beam,
                  self._supports_hotwords)

    def _load(self, model_size, device, compute_type):
        """Carga el modelo en GPU si se puede y, si no, en CPU. Devuelve (dispositivo,
        compute_type, nombre del modelo, modelo). Con el modelo en "auto", cada
        dispositivo lleva el suyo: caer a CPU nunca deja el modelo grande en CPU."""
        auto = model_size == AUTO_MODEL
        attempts = []
        if device != "cpu":
            _add_nvidia_dll_dirs()
            if device == "cuda" or _cuda_available():
                attempts.append(("cuda", compute_type or "int8_float16",
                                 _GPU_MODEL if auto else model_size))
        # CPU: siempre disponible como último intento.
        attempts.append(("cpu", compute_type or "int8", _CPU_MODEL if auto else model_size))
        last_err = None
        for dev, ct, name in attempts:
            try:
                model = WhisperModel(name, device=dev, compute_type=ct)
                if dev == "cuda":
                    _probe(model)
                if dev == "cpu" and len(attempts) > 1:
                    self.fallback_notice = (
                        "No se pudo usar la tarjeta gráfica para transcribir; sigo con "
                        f"el procesador (modelo {name}). Detalle: {last_err}")
                return dev, ct, name, model
            except Exception as e:
                last_err = e
                _log.warning("No se pudo usar Whisper %s en %s/%s: %s", name, dev, ct, e)
        raise TranscriberError(f"No se pudo cargar el modelo Whisper: {last_err}")

    @property
    def device(self) -> str:
        return self._device

    @property
    def model_name(self) -> str:
        return self._model_name

    def transcribe(self, audio: np.ndarray) -> str:
        if audio is None or len(audio) == 0:
            return ""
        try:
            kwargs = dict(
                language=self._language,
                beam_size=self._beam,
                vad_filter=False,                  # el VAD ya segmentó aguas arriba
                condition_on_previous_text=False,  # no arrastrar errores entre enunciados
                temperature=0.0,                   # determinista → menos alucinación
                no_speech_threshold=0.6,
                log_prob_threshold=-1.0,
                compression_ratio_threshold=2.4,
            )
            # NUNCA initial_prompt (se regurgita como si fuera habla). hotwords sesga sin
            # eco; si la versión de faster-whisper no lo soporta, se transcribe sin biasing.
            if self._vocab and self._supports_hotwords:
                kwargs["hotwords"] = self._vocab
            segments, _info = self._model.transcribe(audio, **kwargs)
            parts = []
            for seg in segments:
                if getattr(seg, "no_speech_prob", 0.0) > 0.6:
                    continue
                parts.append(seg.text)
            return "".join(parts).strip()
        except Exception as e:
            _log.warning("transcribe local: %s", e)
            return ""


# ── Nube (API compatible con OpenAI: /audio/transcriptions) ─────────────────────
_BOUNDARY = "----ClassAssistantBoundary7MA4YWxkTrZu0gW"


def _multipart(fields: dict, file_field: str, filename: str, file_bytes: bytes,
               content_type="audio/wav"):
    parts = []
    for k, v in fields.items():
        parts.append(
            (f"--{_BOUNDARY}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n"
             f"{v}\r\n").encode())
    parts.append(
        (f"--{_BOUNDARY}\r\nContent-Disposition: form-data; name=\"{file_field}\"; "
         f"filename=\"{filename}\"\r\nContent-Type: {content_type}\r\n\r\n").encode())
    parts.append(file_bytes)
    parts.append(f"\r\n--{_BOUNDARY}--\r\n".encode())
    return b"".join(parts)


class CloudTranscriber:
    def __init__(self, base_url, api_key, model, language="es", timeout=30, prompt="",
                 temperature=0.0):
        if not SOUNDFILE_AVAILABLE:
            raise TranscriberError("soundfile no está instalado (pip install soundfile).")
        if not base_url or not api_key:
            raise TranscriberError(
                "Falta la URL o la clave de la API de transcripción (Configuración → Transcripción).")
        self._base = base_url.rstrip("/")
        self._key = api_key
        self._model = model or "whisper-1"
        self._language = language
        self._timeout = timeout
        self._prompt = (prompt or "").strip()
        # temperature=0 reduce la alucinación de Whisper. Algunos modelos (p.ej.
        # gpt-4o-transcribe) podrían no aceptarla; si la rechazan, se desactiva sola.
        # Se valida UNA vez aquí: un valor no numérico en el JSON (p.ej. "low") se ignora
        # en vez de romper cada petición con ValueError (transcripción muerta en silencio).
        self._temperature = 0.0
        self._send_temp = False
        if temperature is not None and str(temperature).strip() != "":
            try:
                self._temperature = float(temperature)
                self._send_temp = True
            except (TypeError, ValueError):
                _log.warning("stt_cloud_temperature no es numérico (%r); se ignora.", temperature)

    @property
    def device(self) -> str:
        return "cloud"

    def transcribe(self, audio: np.ndarray) -> str:
        if audio is None or len(audio) == 0:
            return ""
        try:
            buf = io.BytesIO()
            sf.write(buf, audio, 16000, format="WAV", subtype="PCM_16")
            wav = buf.getvalue()
        except Exception as e:  # noqa: BLE001
            _log.warning("cloud STT wav: %s", e)
            return ""
        for attempt in (1, 2):
            try:
                return self._post(wav)
            except urllib.error.HTTPError as e:
                body = self._read_err(e)
                # Si el modelo rechaza 'temperature' (p.ej. gpt-4o-transcribe), la
                # desactivamos y reintentamos UNA vez (en vez de fallar para siempre).
                if (e.code == 400 and self._send_temp and attempt == 1
                        and "temperature" in body.lower()):
                    self._send_temp = False
                    _log.info("cloud STT: el modelo no acepta temperature; se omite.")
                    continue
                # 4xx permanentes (clave, URL o modelo mal) → parar con aviso claro; los
                # transitorios (429/408/409) y 5xx devuelven "" para saltar ese enunciado.
                if e.code < 500 and e.code not in (408, 409, 429):
                    raise TranscriberError(f"Transcripción en la nube: error {e.code}. {body}") from e
                _log.warning("cloud STT HTTP %s: %s", e.code, body)
                return ""
            except TranscriberError:
                raise
            except Exception as e:  # noqa: BLE001
                _log.warning("cloud STT: %s", e)
                return ""
        return ""

    def _post(self, wav: bytes) -> str:
        fields = {"model": self._model, "language": self._language,
                  "response_format": "json"}
        if self._prompt:
            fields["prompt"] = self._prompt   # sesga hacia el vocabulario del curso
        if self._send_temp:
            fields["temperature"] = str(self._temperature)   # ya validado a float en __init__
        body = _multipart(fields, "file", "audio.wav", wav)
        req = urllib.request.Request(  # noqa: S310 — endpoint https de la config
            f"{self._base}/audio/transcriptions", data=body, method="POST",
            headers={"Authorization": f"Bearer {self._key}",
                     "Content-Type": f"multipart/form-data; boundary={_BOUNDARY}"})
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:  # noqa: S310
            raw = resp.read().decode("utf-8", "ignore")
        try:
            return (json.loads(raw).get("text") or "").strip()
        except Exception:  # noqa: BLE001
            return raw.strip()

    @staticmethod
    def _read_err(e) -> str:
        try:
            return e.read().decode("utf-8", "ignore")[:200]
        except Exception:  # noqa: BLE001
            return ""


# ── Nube (Deepgram: API propia, no compatible con OpenAI) ───────────────────────
class DeepgramTranscriber:
    """Deepgram Nova-3: mejor WER del mercado y pensado para voz en vivo. Usa su propia
    API REST (POST de bytes de audio), no el formato /audio/transcriptions de OpenAI."""

    def __init__(self, api_key, model="nova-3", language="es", timeout=30, keywords=""):
        if not SOUNDFILE_AVAILABLE:
            raise TranscriberError("soundfile no está instalado (pip install soundfile).")
        if not api_key:
            raise TranscriberError(
                "Falta la clave de API de Deepgram (Configuración → Transcripción).")
        self._key = api_key
        self._model = model or "nova-3"
        self._language = language
        self._timeout = timeout
        self._keywords = [k.strip() for k in (keywords or "").split(",") if k.strip()]

    @property
    def device(self) -> str:
        return "cloud"

    def _url(self) -> str:
        params = [("model", self._model), ("language", self._language),
                  ("smart_format", "true"), ("punctuate", "true")]
        for k in self._keywords[:50]:   # keyterm sesga el vocabulario en nova-3
            params.append(("keyterm", k))
        return "https://api.deepgram.com/v1/listen?" + urllib.parse.urlencode(params)

    def transcribe(self, audio: np.ndarray) -> str:
        if audio is None or len(audio) == 0:
            return ""
        try:
            buf = io.BytesIO()
            sf.write(buf, audio, 16000, format="WAV", subtype="PCM_16")
            wav = buf.getvalue()
        except Exception as e:  # noqa: BLE001
            _log.warning("deepgram wav: %s", e)
            return ""
        try:
            req = urllib.request.Request(  # noqa: S310 — endpoint https fijo de Deepgram
                self._url(), data=wav, method="POST",
                headers={"Authorization": f"Token {self._key}",
                         "Content-Type": "audio/wav"})
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:  # noqa: S310
                out = json.loads(resp.read().decode("utf-8", "ignore"))
            alts = (((out.get("results") or {}).get("channels") or [{}])[0]
                    .get("alternatives") or [])
            return (alts[0].get("transcript") or "").strip() if alts else ""
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "ignore")[:200]
            except Exception:  # noqa: BLE001
                pass
            # 4xx permanentes (clave/modelo mal) → parar con aviso; transitorios → "".
            if e.code < 500 and e.code not in (408, 409, 429):
                raise TranscriberError(f"Deepgram: error {e.code}. {body}") from e
            _log.warning("deepgram HTTP %s: %s", e.code, body)
            return ""
        except TranscriberError:
            raise
        except Exception as e:  # noqa: BLE001
            _log.warning("deepgram: %s", e)
            return ""


# ── Fábrica ─────────────────────────────────────────────────────────────────────
def make_transcriber(settings, vocab=""):
    """Crea el transcriptor según settings. `vocab` = vocabulario del curso (términos):
    va como `hotwords` (local), `prompt` (OpenAI-compatible) o `keyterm` (Deepgram)."""
    backend = (settings.get("stt_backend") or "local").lower()
    language = settings.get("stt_language", "es")
    if backend == "cloud":
        provider = (settings.get("stt_cloud_provider") or "openai").lower()
        if provider == "deepgram":
            # stt_cloud_model se comparte con el backend OpenAI. Un modelo heredado de
            # OpenAI/Whisper (incl. el default "whisper-1") no existe en Deepgram y daría
            # un 400 permanente que mata el STT → caer a nova-3 en ese caso.
            dg_model = (settings.get("stt_cloud_model", "") or "").strip()
            if not dg_model or dg_model.lower().startswith(
                    ("whisper", "gpt-", "gpt4", "distil")):
                dg_model = "nova-3"
            return DeepgramTranscriber(
                api_key=settings.get("stt_cloud_api_key", ""),
                model=dg_model, language=language, keywords=vocab)
        return CloudTranscriber(
            base_url=settings.get("stt_cloud_base_url", ""),
            api_key=settings.get("stt_cloud_api_key", ""),
            model=settings.get("stt_cloud_model", "whisper-1"),
            language=language, prompt=vocab,
            temperature=settings.get("stt_cloud_temperature", 0.0))
    return LocalWhisperTranscriber(
        model_size=settings.get("stt_model", AUTO_MODEL),
        device=settings.get("stt_device", "auto"),
        language=language, vocab=vocab)
