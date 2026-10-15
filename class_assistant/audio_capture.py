"""
audio_capture.py — Captura de audio del sistema (WASAPI loopback).

Abre el dispositivo de salida por defecto en modo loopback con PyAudioWPatch, recibe
los frames en el callback de PortAudio (su propio hilo), los pasa a mono, los remuestrea
a 16 kHz float32 y los encola para el VAD/STT. Uso: instanciar → start() → leer de
`.frames` (queue) → stop().

Captura TODO lo que suena en el sistema; el usuario debe dejar audible solo la pestaña
de la clase. (Aislar solo Chrome es mejora de fase posterior: ProcTap o VB-CABLE.)

El callback solo hace DSP barato y encola; si el consumidor se atrasa, descarta frames
en lugar de bloquear (la latencia importa más que conservar cada sonido).
"""

import logging
import queue
import sys
import time

import numpy as np

try:
    import pyaudiowpatch as pyaudio
    PYAUDIO_AVAILABLE = True
    _PYAUDIO_IMPORT_ERROR = None
except Exception as _e:   # ImportError (ausente) o OSError (fallo de DLL)
    PYAUDIO_AVAILABLE = False
    _PYAUDIO_IMPORT_ERROR = _e

try:
    from scipy.signal import resample_poly
    SCIPY_AVAILABLE = True
except ImportError:
    SCIPY_AVAILABLE = False

_log = logging.getLogger(__name__)

TARGET_RATE = 16000


class AudioCaptureError(Exception):
    """Error legible relacionado con la captura de audio."""


def default_device_id(source: str):
    """Id del dispositivo predeterminado de Windows ahora mismo — la salida para el
    loopback, la entrada para el micro — o None si no se puede saber (sin winsdk).
    Se consulta a Windows y no a PortAudio: PortAudio solo ve los dispositivos que
    había al iniciarse."""
    try:
        from winsdk.windows.media.devices import AudioDeviceRole, MediaDevice
        if source == "loopback":
            return MediaDevice.get_default_audio_render_id(AudioDeviceRole.DEFAULT)
        return MediaDevice.get_default_audio_capture_id(AudioDeviceRole.DEFAULT)
    except Exception:  # noqa: BLE001 — sin WinRT: no se sigue el dispositivo
        return None


class DefaultDeviceWatcher:
    """Avisa (una vez por cambio) cuando Windows cambia el dispositivo predeterminado,
    p. ej. al conectar unos audífonos. Consulta como mucho cada `interval_s`: se llama
    desde el bucle de captura, que da una vuelta cada pocas décimas de segundo."""

    def __init__(self, source, interval_s=2.0, clock=time.monotonic, probe=None):
        self._probe = probe or (lambda: default_device_id(source))
        self._interval_s = interval_s
        self._clock = clock
        self._next = clock() + interval_s
        self._current = self._probe()

    def changed(self) -> bool:
        if self._current is None:
            return False          # no se puede saber: no se vigila
        now = self._clock()
        if now < self._next:
            return False
        self._next = now + self._interval_s
        current = self._probe()
        if not current or current == self._current:
            return False
        self._current = current
        return True


class AudioCapture:
    def __init__(self, device_index=None, target_rate=TARGET_RATE, queue_max=200,
                 source="loopback"):
        if not PYAUDIO_AVAILABLE:
            raise AudioCaptureError(
                f"No se pudo cargar PyAudioWPatch: {_PYAUDIO_IMPORT_ERROR}. "
                f"Asegúrate de ejecutar con el entorno del proyecto (run.bat). "
                f"Python actual: {sys.executable}")
        self._device_index = device_index
        self._target_rate = target_rate
        self._source = source   # "loopback" (salida del sistema) | "mic" (entrada)
        self._pa = None
        self._stream = None
        self._src_rate = None
        self._channels = 2
        # True si se usa el predeterminado de Windows (por elección o porque el
        # guardado ya no sirve): entonces hay que seguirlo si cambia.
        self.uses_default = False
        self.device_name = ""
        # Búferes float32 mono a 16 kHz, listos para VAD/STT
        self.frames: queue.Queue = queue.Queue(maxsize=queue_max)

    # ── Selección de dispositivo ────────────────────────────────────────────────
    def _pick_loopback_device(self):
        """Devuelve el dispositivo loopback de la salida por defecto."""
        try:
            wasapi = self._pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        except OSError as e:
            raise AudioCaptureError("WASAPI no está disponible en este sistema.") from e
        default_out = self._pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
        if default_out.get("isLoopbackDevice", False):
            return default_out
        # El altavoz por defecto no es loopback: buscar su gemelo loopback por nombre
        for i in range(self._pa.get_device_count()):
            info = self._pa.get_device_info_by_index(i)
            if info.get("isLoopbackDevice") and default_out["name"] in info["name"]:
                return info
        # Último recurso: helper de PyAudioWPatch
        try:
            return self._pa.get_default_wasapi_loopback()
        except Exception as e:
            raise AudioCaptureError("No se encontró un dispositivo de loopback WASAPI.") from e

    def _pick_input_device(self):
        """Devuelve el micrófono (dispositivo de entrada) por defecto."""
        try:
            return self._pa.get_default_input_device_info()
        except Exception as e:
            raise AudioCaptureError("No se encontró un micrófono por defecto.") from e

    def _resolve_device(self):
        """Dispositivo a abrir. Si hay un índice guardado pero ya no existe o no sirve
        como entrada (desconectado, índices reordenados), cae al predeterminado en vez
        de hacer fallar todo el worker."""
        if self._device_index is not None:
            try:
                info = self._pa.get_device_info_by_index(self._device_index)
                if int(info.get("maxInputChannels", 0)) > 0:
                    return info
                _log.warning("Dispositivo %s sin canales de entrada; uso el predeterminado.",
                             self._device_index)
            except Exception as e:
                _log.warning("Dispositivo guardado %s no disponible (%s); uso el predeterminado.",
                             self._device_index, e)
        self.uses_default = True
        return self._pick_input_device() if self._source == "mic" else self._pick_loopback_device()

    # ── Ciclo de vida ───────────────────────────────────────────────────────────
    def start(self):
        self._pa = pyaudio.PyAudio()
        dev = self._resolve_device()

        # Abrir SIEMPRE a la tasa nativa del dispositivo (WASAPI no remuestrea solo)
        self.device_name = str(dev.get("name", ""))
        self._src_rate = int(dev["defaultSampleRate"])
        self._channels = int(dev["maxInputChannels"]) or 2

        self._stream = self._pa.open(
            format=pyaudio.paInt16,
            channels=self._channels,
            rate=self._src_rate,
            frames_per_buffer=max(256, int(self._src_rate * 0.05)),  # ~50 ms
            input=True,
            input_device_index=dev["index"],
            stream_callback=self._on_audio,
        )
        self._stream.start_stream()
        _log.info("Captura iniciada: '%s' @ %d Hz ×%d",
                  dev["name"], self._src_rate, self._channels)

    def _on_audio(self, in_data, frame_count, time_info, status):
        try:
            audio = np.frombuffer(in_data, dtype=np.int16).astype(np.float32) / 32768.0
            if self._channels > 1:
                audio = audio.reshape(-1, self._channels).mean(axis=1)
            if self._src_rate != self._target_rate and SCIPY_AVAILABLE:
                audio = resample_poly(audio, self._target_rate, self._src_rate)
            audio = np.ascontiguousarray(audio, dtype=np.float32)
            try:
                self.frames.put_nowait(audio)
            except queue.Full:
                pass  # consumidor atrasado → descartar este búfer
        except Exception as e:
            _log.warning("callback de audio: %s", e)
        return (None, pyaudio.paContinue)

    def stop(self):
        try:
            if self._stream is not None:
                self._stream.stop_stream()
                self._stream.close()
        except Exception as e:
            _log.warning("stop stream: %s", e)
        finally:
            self._stream = None
            if self._pa is not None:
                try:
                    self._pa.terminate()
                except Exception:
                    pass
                self._pa = None

    @staticmethod
    def list_output_loopback_devices():
        """Lista (index, name) de dispositivos loopback (audio de la clase)."""
        if not PYAUDIO_AVAILABLE:
            return []
        pa = pyaudio.PyAudio()
        out = []
        try:
            for i in range(pa.get_device_count()):
                info = pa.get_device_info_by_index(i)
                if info.get("isLoopbackDevice"):
                    out.append((i, info["name"]))
        finally:
            pa.terminate()
        return out

    @staticmethod
    def list_input_devices():
        """Lista (index, name) de micrófonos reales de WASAPI (sin loopback, sin
        pseudo-dispositivos MME/DirectSound como 'Sound Mapper' ni duplicados por API)."""
        if not PYAUDIO_AVAILABLE:
            return []
        pa = pyaudio.PyAudio()
        out = []
        try:
            try:
                wasapi_index = pa.get_host_api_info_by_type(pyaudio.paWASAPI)["index"]
            except Exception:
                wasapi_index = None
            for i in range(pa.get_device_count()):
                info = pa.get_device_info_by_index(i)
                if int(info.get("maxInputChannels", 0)) <= 0 or info.get("isLoopbackDevice"):
                    continue
                if wasapi_index is not None and info.get("hostApi") != wasapi_index:
                    continue
                out.append((i, info["name"]))
        finally:
            pa.terminate()
        return out
