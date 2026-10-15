"""
vad.py — Segmentación de voz con Silero VAD.

Convierte el flujo continuo de audio (float32 mono 16 kHz) en *enunciados* completos
listos para transcribir. Usa Silero `VADIterator`, que ya maneja internamente el
pre-roll (`speech_pad_ms`) y el colgado de silencio (`min_silence_duration_ms`):
emite 'start' al detectar voz y 'end' tras suficiente silencio. Aquí recolectamos las
muestras entre 'start' y 'end' y las entregamos como un solo segmento.

Silero exige ventanas EXACTAS de 512 muestras a 16 kHz; por eso acumulamos un "tail"
entre búferes para no romper ese tamaño.

── Política de corte (latencia ↔ enunciados completos) ──
Los parámetros de abajo son el principal mando de ese equilibrio y se pueden afinar:
  · min_silence_ms  : silencio para cerrar un enunciado (más bajo = más reactivo,
                      pero parte frases; más alto = frases completas, más latencia).
  · speech_pad_ms   : margen para no recortar el primer/último fonema.
  · max_utterance_s : corte forzado para que un monólogo largo no se acumule sin fin.
                      El corte se hace en la pausa más marcada de los últimos
                      segundos (ver `quietest_cut`), no en el instante exacto: partir
                      una palabra por la mitad estropea las dos mitades.
"""

import logging

import numpy as np

try:
    import torch
    from silero_vad import VADIterator, load_silero_vad
    SILERO_AVAILABLE = True
except ImportError:
    SILERO_AVAILABLE = False

_log = logging.getLogger(__name__)

_WINDOW = 512   # muestras por frame que exige Silero a 16 kHz


# Corte forzado: dónde buscar la pausa y con qué resolución.
_CUT_SEARCH_S = 3.0     # se busca en los últimos N segundos del enunciado
_CUT_WINDOW_S = 0.10    # ventana de energía: una pausa entre palabras dura ~100 ms
_CUT_HOP_S = 0.02
# Resto tras un corte forzado que NO merece transcribirse: corto y mucho más flojo
# que lo que se acababa de decir (ver `is_silent_tail`).
_TAIL_MAX_S = 2.0
_TAIL_RMS_RATIO = 0.25
# Vaciado a petición (rescate): menos audio que esto no llega a ser una palabra.
_FLUSH_MIN_S = 0.4


class VADError(Exception):
    pass


def quietest_cut(audio: np.ndarray, sample_rate: int = 16000) -> int:
    """Índice por el que partir un enunciado que alcanzó la duración máxima: el
    centro de la ventana con MENOS energía de sus últimos segundos (la pausa más
    marcada). Lo que queda después del corte arranca el enunciado siguiente.

    Si el audio es más corto que la zona de búsqueda no hay nada que elegir: se
    corta al final."""
    n = len(audio)
    search = int(_CUT_SEARCH_S * sample_rate)
    win = int(_CUT_WINDOW_S * sample_rate)
    hop = int(_CUT_HOP_S * sample_rate)
    if n <= search or win <= 0 or hop <= 0:
        return n
    start = n - search
    # Energía por ventana con una suma acumulada (sin bucles sobre muestras).
    squared = np.concatenate(([0.0], np.cumsum(audio[start:].astype(np.float64) ** 2)))
    offsets = np.arange(0, search - win + 1, hop)
    energy = squared[offsets + win] - squared[offsets]
    return start + int(offsets[int(np.argmin(energy))]) + win // 2


def _rms(audio: np.ndarray) -> float:
    return float(np.sqrt(np.mean(audio.astype(np.float64) ** 2))) if len(audio) else 0.0


def is_silent_tail(rest: np.ndarray, reference_rms: float, sample_rate: int = 16000) -> bool:
    """¿El resto que quedó tras un corte forzado es solo la cola de silencio?

    Pasa cuando el profesor deja de hablar justo al llegar a la duración máxima: el
    corte cae en la pausa y lo que sobra es silencio con el ruido de fondo. Mandarlo
    a Whisper hace que invente una frase (medido: «ITIL 5» sobre 1 s de casi silencio).
    Se reconoce por ser corto y mucho más flojo que el tramo recién emitido
    (`reference_rms`); una palabra final real mantiene un nivel parecido."""
    if len(rest) >= _TAIL_MAX_S * sample_rate:
        return False
    return _rms(rest) < _TAIL_RMS_RATIO * reference_rms


class VoiceSegmenter:
    def __init__(self, sample_rate=16000, threshold=0.5,
                 min_silence_ms=600, speech_pad_ms=300, max_utterance_s=20):
        if not SILERO_AVAILABLE:
            raise VADError("silero-vad no está instalado (pip install silero-vad).")
        self._sr = sample_rate
        self._model = load_silero_vad()
        self._it = VADIterator(
            self._model, threshold=threshold, sampling_rate=sample_rate,
            min_silence_duration_ms=min_silence_ms, speech_pad_ms=speech_pad_ms)
        self._tail = np.zeros(0, dtype=np.float32)
        self._collecting = False
        self._utter = []
        self._utter_len = 0
        self._max_samples = int(max_utterance_s * sample_rate)
        self._cut_rms = None   # nivel del tramo emitido en el último corte forzado

    def reset(self):
        try:
            self._it.reset_states()
        except Exception:
            pass
        self._tail = np.zeros(0, dtype=np.float32)
        self._collecting = False
        self._utter = []
        self._utter_len = 0
        self._cut_rms = None

    def flush(self):
        """Entrega YA lo recogido del enunciado en curso, sin esperar a la pausa que lo
        cerraría (None si no hay nada que valga). Para el rescate: el alumno lo pulsa
        justo cuando el profesor acaba de preguntar, y esas últimas palabras aún no
        se habían transcrito. El segmentador sigue recogiendo lo que venga después."""
        if not self._collecting or self._utter_len < _FLUSH_MIN_S * self._sr:
            return None
        audio = np.concatenate(self._utter)
        self._utter = []
        self._utter_len = 0
        self._cut_rms = _rms(audio)   # lo que siga se juzga como resto de un corte
        return audio

    def process(self, audio: np.ndarray):
        """Procesa un búfer y devuelve una lista de enunciados (np.float32) listos para STT."""
        out = []
        buf = np.concatenate([self._tail, audio]) if self._tail.size else audio
        n = (len(buf) // _WINDOW) * _WINDOW
        self._tail = buf[n:].copy()

        for i in range(0, n, _WINDOW):
            frame = buf[i:i + _WINDOW]
            if self._collecting:
                self._utter.append(frame)
                self._utter_len += _WINDOW

            res = self._it(torch.from_numpy(frame), return_seconds=False)
            if res is not None:
                if "start" in res:
                    self._collecting = True
                    self._utter = [frame]
                    self._utter_len = _WINDOW
                    self._cut_rms = None
                elif "end" in res and self._collecting:
                    utter = np.concatenate(self._utter)
                    if self._cut_rms is None or not is_silent_tail(
                            utter, self._cut_rms, self._sr):
                        out.append(utter)
                    self._cut_rms = None
                    self._collecting = False
                    self._utter = []
                    self._utter_len = 0

            # Corte forzado de monólogos largos (sigue recolectando tras emitir): se
            # parte en la pausa más marcada y el resto abre el enunciado siguiente.
            if self._collecting and self._utter_len >= self._max_samples:
                audio = np.concatenate(self._utter)
                cut = quietest_cut(audio, self._sr)
                out.append(audio[:cut])
                self._cut_rms = _rms(audio[:cut])
                rest = audio[cut:]
                self._utter = [rest] if len(rest) else []
                self._utter_len = len(rest)

        return out
