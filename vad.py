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
"""

import logging

import numpy as np

try:
    import torch
    from silero_vad import load_silero_vad, VADIterator
    SILERO_AVAILABLE = True
except ImportError:
    SILERO_AVAILABLE = False

_log = logging.getLogger(__name__)

_WINDOW = 512   # muestras por frame que exige Silero a 16 kHz


class VADError(Exception):
    pass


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

    def reset(self):
        try:
            self._it.reset_states()
        except Exception:
            pass
        self._tail = np.zeros(0, dtype=np.float32)
        self._collecting = False
        self._utter = []
        self._utter_len = 0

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
                elif "end" in res and self._collecting:
                    out.append(np.concatenate(self._utter))
                    self._collecting = False
                    self._utter = []
                    self._utter_len = 0

            # Corte forzado de monólogos largos (sigue recolectando tras emitir)
            if self._collecting and self._utter_len >= self._max_samples:
                out.append(np.concatenate(self._utter))
                self._utter = []
                self._utter_len = 0

        return out
