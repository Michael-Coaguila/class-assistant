"""
settings.py — Configuración persistente del Asistente de clase.

Guarda un único JSON junto al script/ejecutable, con escritura atómica y una copia
de respaldo (.bak) para resistir cierres bruscos. Adaptado del ProfileManager de
macro-quick-access, pero simplificado: aquí no hay perfiles, solo ajustes globales
(geometría, opacidad, proveedor de LLM, backend de STT, dispositivo de audio…).
"""

import json
import logging
import os
import sys

_log = logging.getLogger(__name__)


def _data_path(filename: str) -> str:
    """Ruta de lectura/escritura junto al .exe (o al script en desarrollo)."""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, filename)


# Valores por defecto. Cualquier clave nueva se rellena sola al cargar (forward-compat).
_DEFAULTS = {
    # Ventana
    "window_pos": None,            # [x, y] o None = posición por defecto del SO
    "window_size": [380, 520],
    "window_opacity": 0.92,        # 0.30–1.00

    # LLM (proveedor configurable: anthropic | openai | gemini | compatible).
    # Por defecto: DeepSeek, que usa la API compatible con OpenAI vía base_url.
    "llm_provider": "openai",
    "llm_api_key": "",                          # ← pega aquí tu clave de DeepSeek
    "llm_base_url": "https://api.deepseek.com",
    "llm_model_fast": "deepseek-v4-flash",      # rápido (modo sin pensar): respuestas en vivo
    "llm_model_deep": "deepseek-v4-pro",        # a fondo: preguntas difíciles (Fase 3)

    # Visión (explicar diapositivas): la API de DeepSeek es SOLO texto, así que las
    # capturas usan un proveedor aparte. Gemini tiene nivel gratuito con visión.
    "vision_provider": "gemini",   # gemini | openai (compatible) | anthropic
    "vision_api_key": "",
    "vision_base_url": "",         # solo para openai-compatible
    "vision_model": "gemini-2.5-flash",

    # STT (transcripción): local | cloud
    "stt_backend": "local",        # local | cloud
    "stt_model": "small",          # (local) tiny|base|small|medium|large-v3
    "stt_device": "auto",          # (local) auto|cuda|cpu
    "stt_language": "es",
    # STT en la nube
    "stt_cloud_provider": "openai",  # openai (compatible: OpenAI/Groq) | deepgram
    "stt_cloud_base_url": "https://api.openai.com/v1",
    "stt_cloud_api_key": "",
    "stt_cloud_model": "whisper-1",
    "stt_cloud_temperature": 0.0,  # (nube) 0 reduce alucinación; "" = no enviar el parámetro

    # VAD (segmentación de voz): más silencio = menos cortes a media frase; menos duración
    # máxima = trocea los monólogos continuos (donde Whisper más alucina).
    "vad_min_silence_ms": 700,
    "vad_max_utterance_s": 14,

    # Anti-alucinación de la transcripción (independiente del proveedor; ver transcript_filter.py).
    # Whisper alucina sobre todo en silencio/ruido: inventa palabras, repite en bucle
    # ("universidad de la, universidad de la…") y suelta frases de YouTube ("suscríbete").
    "stt_min_rms": 0.005,          # descarta enunciados casi-mudos ANTES del STT (0 = desactivado)
    "stt_clean_transcript": True,  # colapsa repeticiones y borra frases-artefacto tras el STT

    # Audio (None = predeterminado de Windows)
    "audio_device_index": None,    # loopback de la salida (audio de la clase)
    "mic_device_index": None,      # micrófono (tu voz)

    # Comportamiento
    "proactive_enabled": True,
    "context_minutes": 8,          # ventana verbatim reciente para el contexto
    # Supresión de eco del micrófono: ignora lo que el micro capta mientras el audio
    # del sistema (profesor) está sonando. Con auriculares puedes ponerlo en false.
    "mic_echo_suppression": True,

    # Contexto del curso (mejora la transcripción Y las respuestas)
    "course_folder": "",    # curso/carpeta que agrupa las clases, p. ej. "Redes de Computadoras"
    "course_topic": "",     # tema de LA CLASE, p. ej. "Subnetting y VLSM"
    "course_terms": "",     # términos técnicos separados por comas (sesgan el STT)
}

_OPACITY_MIN, _OPACITY_MAX = 0.30, 1.0


class Settings:
    """Ajustes globales con persistencia atómica."""

    FILENAME = "class_assistant_settings.json"

    def __init__(self):
        self._path = _data_path(self.FILENAME)
        self._data = dict(_DEFAULTS)
        self._load()
        # Materializar el archivo en el primer arranque para que el usuario pueda
        # editar su proveedor/clave de LLM a mano.
        if not os.path.exists(self._path):
            self.save()

    # ── Carga / guardado ──────────────────────────────────────────────────────
    def _load(self):
        for src in (self._path, self._path + ".bak"):
            try:
                with open(src, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                if isinstance(saved, dict):
                    merged = dict(_DEFAULTS)
                    merged.update({k: v for k, v in saved.items() if k in _DEFAULTS})
                    self._data = merged
                    return
            except FileNotFoundError:
                continue
            except Exception as e:
                _log.warning("No se pudo leer %s: %s", src, e)
        self._data = dict(_DEFAULTS)

    def save(self):
        """Escritura atómica: temp → respaldo → replace."""
        tmp = self._path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
            if os.path.exists(self._path):
                try:
                    os.replace(self._path, self._path + ".bak")
                except Exception:
                    pass
            os.replace(tmp, self._path)
        except Exception as e:
            _log.warning("No se pudo guardar settings: %s", e)

    # ── Acceso genérico ───────────────────────────────────────────────────────
    def get(self, key, default=None):
        if key in self._data:
            return self._data[key]
        return default if default is not None else _DEFAULTS.get(key)

    def set(self, key, value):
        self._data[key] = value
        self.save()

    # ── Accesores específicos (azúcar) ─────────────────────────────────────────
    def get_window_pos(self):
        p = self._data.get("window_pos")
        return (int(p[0]), int(p[1])) if p else None

    def save_window_pos(self, x, y):
        self._data["window_pos"] = [int(x), int(y)]
        self.save()

    def get_window_size(self):
        s = self._data.get("window_size") or _DEFAULTS["window_size"]
        return (int(s[0]), int(s[1]))

    def save_window_size(self, w, h):
        self._data["window_size"] = [int(w), int(h)]
        self.save()

    def get_opacity(self) -> float:
        return float(self._data.get("window_opacity", 0.92))

    def set_opacity(self, value: float):
        self._data["window_opacity"] = round(max(_OPACITY_MIN, min(_OPACITY_MAX, value)), 2)
        self.save()

    def llm_config(self) -> dict:
        """Snapshot de la config de LLM para pasar a llm_client (Fase 1)."""
        return {
            "provider": self._data.get("llm_provider", "anthropic"),
            "api_key": self._data.get("llm_api_key", ""),
            "base_url": self._data.get("llm_base_url", ""),
            "model_fast": self._data.get("llm_model_fast", ""),
            "model_deep": self._data.get("llm_model_deep", ""),
        }

    def vision_config(self) -> dict:
        """Config del proveedor de VISIÓN (diapositivas). Es un cliente aparte porque la
        API de DeepSeek es solo texto (verificado: rechaza image_url con 400)."""
        model = self._data.get("vision_model", "")
        return {
            "provider": self._data.get("vision_provider", "gemini"),
            "api_key": self._data.get("vision_api_key", ""),
            "base_url": self._data.get("vision_base_url", ""),
            "model_fast": model,
            "model_deep": model,
        }
