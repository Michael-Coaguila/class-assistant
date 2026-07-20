"""
settings.py — Configuración persistente del Asistente de clase.

Guarda un único JSON en %APPDATA%\\ClassAssistant, con escritura atómica y una
copia de respaldo (.bak) para resistir cierres bruscos. Adaptado del
ProfileManager de macro-quick-access, pero simplificado: aquí no hay perfiles,
solo ajustes globales (geometría, opacidad, proveedor de LLM, backend de STT,
dispositivo de audio…).

Los datos viven fuera del directorio del programa: una app instalada no puede
escribir junto a sus archivos, y el directorio de desarrollo puede estar
sincronizado a la nube (las claves API no deben salir de la máquina). Las
claves API se guardan cifradas con DPAPI (ligadas al usuario de Windows).
"""

import json
import logging
import os
from typing import Any

_log = logging.getLogger(__name__)

_APP_DIRNAME = "ClassAssistant"


def _appdata_dir() -> str:
    """Directorio de datos del usuario (%APPDATA%\\ClassAssistant), creado si falta."""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, _APP_DIRNAME)
    os.makedirs(d, exist_ok=True)
    return d


def _data_path(filename: str) -> str:
    """Ruta de lectura/escritura para datos persistentes del usuario."""
    return os.path.join(_appdata_dir(), filename)


def _log_path() -> str:
    """Ruta del log (%LOCALAPPDATA%: es ruido local, no debe ir a perfiles móviles)."""
    base = os.environ.get("LOCALAPPDATA") or _appdata_dir()
    d = os.path.join(base, _APP_DIRNAME)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "class_assistant.log")


def _legacy_dir() -> str:
    """Ubicación histórica de los datos: la raíz del proyecto (cuando el código
    era plano, los JSON vivían junto a los .py; ahora este archivo está un nivel
    más adentro, en el paquete)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def migrate_legacy_data() -> None:
    """Migración única desde la ubicación vieja (junto al script) a %APPDATA%.

    Copia settings (+ .bak), el material del curso y las sesiones. No borra los
    originales (el directorio viejo puede estar sincronizado a la nube; borrar
    ahí es decisión del usuario). Idempotente: si ya hay settings nuevos, no hace nada.
    """
    import shutil

    new_settings = _data_path(Settings.FILENAME)
    old_dir = _legacy_dir()
    old_settings = os.path.join(old_dir, Settings.FILENAME)
    if os.path.exists(new_settings) or not os.path.exists(old_settings):
        return
    # Nombres literales para no importar course_context/session_store (ciclo de imports).
    for name in (Settings.FILENAME, Settings.FILENAME + ".bak", "class_assistant_course.json"):
        src = os.path.join(old_dir, name)
        if os.path.exists(src):
            try:
                shutil.copy2(src, _data_path(name))
            except Exception as e:
                _log.warning("No se pudo migrar %s: %s", name, e)
    old_sessions = os.path.join(old_dir, "sessions")
    new_sessions = _data_path("sessions")
    if os.path.isdir(old_sessions) and not os.path.isdir(new_sessions):
        try:
            shutil.copytree(old_sessions, new_sessions)
        except Exception as e:
            _log.warning("No se pudieron migrar las sesiones: %s", e)
    _log.warning("Datos migrados a %s (los originales siguen en %s; puedes borrarlos).",
                 _appdata_dir(), old_dir)


# ── Cifrado DPAPI de claves API (ligado al usuario de Windows) ────────────────
_DPAPI_PREFIX = "dpapi:"


def _protect(value: str):
    """Cifra un secreto con DPAPI → "dpapi:<base64>", o None si no se pudo.

    Nunca degrada a texto plano: si DPAPI falla, el llamador decide (save() omite
    la clave del disco y lo registra en secret_errors para avisar en la UI)."""
    try:
        import base64

        import win32crypt
        blob = win32crypt.CryptProtectData(value.encode("utf-8"), _APP_DIRNAME, None, None, None, 0)
        return _DPAPI_PREFIX + base64.b64encode(blob).decode("ascii")
    except Exception as e:
        _log.warning("No se pudo cifrar la clave con DPAPI: %s", e)
        return None


def _unprotect(value):
    """Descifra un valor "dpapi:...". Texto plano (settings viejos) pasa tal cual;
    None si el blob no se pudo descifrar (típico: settings copiados de otro
    usuario/máquina — el llamador lo registra para que la UI pida la clave)."""
    if not isinstance(value, str) or not value.startswith(_DPAPI_PREFIX):
        return value
    try:
        import base64

        import win32crypt
        raw = base64.b64decode(value[len(_DPAPI_PREFIX):])
        return win32crypt.CryptUnprotectData(raw, None, None, None, 0)[1].decode("utf-8")
    except Exception as e:
        _log.warning("No se pudo descifrar una clave API (¿otro usuario/PC?): %s", e)
        return None


def _is_secret_key(key: str) -> bool:
    return key.endswith("_api_key")


# Valores por defecto. Cualquier clave nueva se rellena sola al cargar (forward-compat).
_DEFAULTS: dict[str, Any] = {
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

    # Sesiones (historial de clases en disco)
    "sessions_enabled": True,        # guardar transcripción + Q&A de cada clase
    "session_retention_days": 90,    # borrar clases más viejas que N días (0 = conservar todo)

    # Comportamiento
    "privacy_notice_ack": False,   # aviso de privacidad (LLM en la nube) ya mostrado
    "proactive_enabled": True,
    "context_minutes": 8,          # ventana verbatim reciente para el contexto
    # Supresión de eco del micrófono: ignora lo que el micro capta mientras el audio
    # del sistema (profesor) está sonando. Con auriculares puedes ponerlo en false.
    "mic_echo_suppression": True,

    # Contexto del curso (mejora la transcripción Y las respuestas)
    "course_folder": "",    # curso/carpeta que agrupa las clases, p. ej. "Redes de Computadoras"
    "course_topic": "",     # tema de LA CLASE, p. ej. "Subnetting y VLSM"
    "course_terms": "",     # términos técnicos separados por comas (sesgan el STT)

    # Actualizaciones automáticas (solo app instalada; en desarrollo se desactiva solo)
    "update_check_enabled": True,
    "update_repo": "Michael-Coaguila/class-assistant-releases",  # repo público de releases
    "update_last_check": 0,   # epoch del último check (throttle de 24 h)
}

_OPACITY_MIN, _OPACITY_MAX = 0.30, 1.0


class Settings:
    """Ajustes globales con persistencia atómica."""

    FILENAME = "class_assistant_settings.json"

    def __init__(self):
        self._path = _data_path(self.FILENAME)
        self._data = dict(_DEFAULTS)
        # Claves API con problemas de cifrado: {setting: "ilegible" | "no_cifrada"}.
        # La UI lo consulta (secret_errors) para pedir la clave de nuevo o avisar.
        self._secret_errors = {}
        self._load()
        # Materializar el archivo en el primer arranque para que el usuario pueda
        # editar su proveedor/clave de LLM a mano.
        if not os.path.exists(self._path):
            self.save()

    # ── Carga / guardado ──────────────────────────────────────────────────────
    def _load(self):
        for src in (self._path, self._path + ".bak"):
            try:
                with open(src, encoding="utf-8") as f:
                    saved = json.load(f)
                if isinstance(saved, dict):
                    merged = dict(_DEFAULTS)
                    merged.update({k: v for k, v in saved.items() if k in _DEFAULTS})
                    for k in merged:
                        if _is_secret_key(k):
                            val = _unprotect(merged[k])
                            if val is None:
                                # Blob ilegible (¿otro usuario/PC?): se descarta y
                                # la UI pedirá la clave de nuevo.
                                self._secret_errors[k] = "ilegible"
                                val = ""
                            merged[k] = val
                    self._data = merged
                    return
            except FileNotFoundError:
                continue
            except Exception as e:
                _log.warning("No se pudo leer %s: %s", src, e)
        self._data = dict(_DEFAULTS)

    def save(self):
        """Escritura atómica: temp → respaldo → replace. Las claves API van cifradas.

        Si DPAPI falla, la clave NO se escribe (ni cifrada ni en claro): se conserva
        solo en memoria para esta sesión y queda registrada en secret_errors."""
        on_disk = {}
        for k, v in self._data.items():
            if _is_secret_key(k) and v:
                enc = _protect(v)
                if enc is None:
                    self._secret_errors[k] = "no_cifrada"
                    continue
                self._secret_errors.pop(k, None)  # clave re-guardada con éxito
                on_disk[k] = enc
            else:
                on_disk[k] = v
        tmp = self._path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(on_disk, f, ensure_ascii=False, indent=2)
            if os.path.exists(self._path):
                try:
                    os.replace(self._path, self._path + ".bak")
                except Exception:
                    pass
            os.replace(tmp, self._path)
        except Exception as e:
            _log.warning("No se pudo guardar settings: %s", e)

    # ── Acceso genérico ───────────────────────────────────────────────────────
    def secret_errors(self) -> dict:
        """Claves API problemáticas: "ilegible" (blob DPAPI de otro usuario/PC;
        hay que reintroducirla) o "no_cifrada" (DPAPI falló al guardar; la clave
        vive solo en memoria esta sesión)."""
        return dict(self._secret_errors)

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
