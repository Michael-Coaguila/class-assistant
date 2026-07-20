"""
llm_client.py — Cliente LLM agnóstico de proveedor.

Generaliza el patrón de macro-quick-access/ai_profile.py: transporte con `urllib`
(sin SDK, cero dependencias nuevas) y errores legibles (`AIError`), pero con `system`,
historial multi-turno y tres adaptadores que normalizan los formatos de cada API:

  · anthropic  → Claude (Messages API)
  · openai     → ChatGPT y cualquier endpoint compatible con OpenAI (OpenRouter,
                 Ollama, LM Studio…) vía `base_url`
  · gemini     → Google Gemini (generateContent / streamGenerateContent)

Interfaz común:
    client = LLMClient(settings.llm_config())
    texto  = client.complete(system, messages, max_tokens, deep=False)
    for chunk in client.stream(system, messages, max_tokens):  # Fase 2
        ...

`messages` es una lista de {"role": "user"|"assistant", "content": ...} donde `content`
es un `str` (texto plano, el caso común) o una LISTA de partes multimodales en formato
neutro, que cada adaptador traduce a su API:

    {"type": "text",  "text": "..."}
    {"type": "image", "media_type": "image/jpeg", "data": "<base64 SIN prefijo>"}

El proveedor, modelo y clave salen de la configuración (settings); cambiar de cuenta =
editar settings. `complete/stream` aceptan `timeout=` por llamada (p. ej. resúmenes
largos o visión), con el del constructor como valor por defecto.
"""

import json
import logging
import random
import time
import urllib.error
import urllib.request

_log = logging.getLogger(__name__)

# Reintentos de red: 3 intentos con backoff exponencial + jitter (~0.5 / 1 / 2 s).
# Solo errores transitorios; los 4xx de auth/parámetros fallan a la primera.
_RETRY_ATTEMPTS = 3
_RETRY_BASE_S = 0.5


class AIError(Exception):
    """Error legible para mostrar al usuario."""


# ── Transporte ───────────────────────────────────────────────────────────────────
def _retryable(exc) -> bool:
    """Transitorios: red caída/timeout (URLError/OSError), 429 y 5xx. Los demás 4xx
    (clave mala, modelo inexistente…) no: reintentarlos solo repite el mismo fallo."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or exc.code >= 500
    return isinstance(exc, OSError)   # URLError y socket.timeout son OSError


def _to_ai_error(e) -> AIError:
    if isinstance(e, urllib.error.HTTPError):
        body = ""
        try:
            body = e.read().decode("utf-8", "ignore")[:300]
        except Exception:
            pass
        if e.code == 429:
            return AIError("Límite de peticiones alcanzado (429). Espera ~1 minuto y "
                           "reintenta.")
        return AIError(f"La API respondió {e.code}. {body}")
    if isinstance(e, urllib.error.URLError):
        return AIError(f"No se pudo conectar con la API: {e.reason}")
    return AIError(f"Error llamando a la API: {e}")


def _post(url, headers, payload, timeout, stream=False):
    """POST JSON con reintentos ante errores transitorios.

    En streaming solo se reintenta el ESTABLECIMIENTO de la conexión (antes del
    primer token): un corte a mitad de flujo se propaga al llamador, porque
    reintentar entonces duplicaría el texto ya mostrado en la UI."""
    data = json.dumps(payload).encode("utf-8")
    last = None
    for attempt in range(_RETRY_ATTEMPTS):
        if attempt:
            delay = _RETRY_BASE_S * (2 ** (attempt - 1))
            time.sleep(delay * (1.0 + random.random()))  # noqa: S311 — jitter, no criptografía
            _log.info("LLM: reintento %d/%d tras error transitorio: %s",
                      attempt + 1, _RETRY_ATTEMPTS, last)
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")  # noqa: S310 — endpoints https de la config
        try:
            resp = urllib.request.urlopen(req, timeout=timeout)  # noqa: S310
            if stream:
                return resp  # iterable de líneas (SSE); el llamador lo cierra
            with resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            last = e
            if not _retryable(e):
                break
    raise _to_ai_error(last) from last


def _sse_lines(resp):
    """Itera los payloads JSON de un flujo SSE (líneas 'data: {...}')."""
    try:
        for raw in resp:
            line = raw.decode("utf-8", "ignore").strip()
            if not line or not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                yield json.loads(payload)
            except Exception:
                continue
    finally:
        resp.close()


# ── Conversión de contenido multimodal (formato neutro → cada API) ────────────────
def _openai_content(content):
    """str → tal cual; lista de partes → content-array estilo OpenAI (imagen = data URL)."""
    if isinstance(content, str):
        return content
    parts = []
    for p in content:
        if p.get("type") == "image":
            mime = p.get("media_type", "image/jpeg")
            parts.append({"type": "image_url",
                          "image_url": {"url": f"data:{mime};base64,{p.get('data', '')}"}})
        else:
            parts.append({"type": "text", "text": p.get("text", "")})
    return parts


def _anthropic_content(content):
    if isinstance(content, str):
        return content
    parts = []
    for p in content:
        if p.get("type") == "image":
            parts.append({"type": "image",
                          "source": {"type": "base64",
                                     "media_type": p.get("media_type", "image/jpeg"),
                                     "data": p.get("data", "")}})
        else:
            parts.append({"type": "text", "text": p.get("text", "")})
    return parts


def _gemini_parts(content):
    if isinstance(content, str):
        return [{"text": content}]
    parts = []
    for p in content:
        if p.get("type") == "image":
            parts.append({"inline_data": {"mime_type": p.get("media_type", "image/jpeg"),
                                          "data": p.get("data", "")}})
        else:
            parts.append({"text": p.get("text", "")})
    return parts


# ── Cliente ──────────────────────────────────────────────────────────────────────
class LLMClient:
    def __init__(self, config: dict, timeout: int = 30):
        self._provider = (config.get("provider") or "anthropic").strip().lower()
        self._key = (config.get("api_key") or "").strip()
        self._base_url = (config.get("base_url") or "").strip()
        self._model_fast = (config.get("model_fast") or "").strip()
        self._model_deep = (config.get("model_deep") or "").strip()
        self._timeout = timeout

    def is_configured(self) -> bool:
        if self._key:
            return True
        # Endpoints LOCALES OpenAI-compatibles (Ollama, LM Studio) pueden no requerir clave;
        # los remotos (DeepSeek, OpenAI, OpenRouter…) sí necesitan clave.
        if self._provider == "openai" and self._base_url:
            host = self._base_url.lower()
            if "localhost" in host or "127.0.0.1" in host:
                return True
        return False

    def _resolve_model(self, model, deep):
        if model:
            return model
        return self._model_deep if deep else self._model_fast

    def _stream_sse(self, url, headers, body, timeout, extract):
        """Bucle de streaming común a los tres proveedores: abre el POST SSE y cede
        los trozos de texto que `extract` saque de cada evento. Eventos sin texto o
        con otra forma (pings, metadatos) se ignoran sin romper el flujo.

        Los `_complete` NO se unifican a propósito: el de Gemini diagnostica truncados
        y bloqueos de seguridad que los otros no tienen; forzarlos a un molde común
        los haría menos claros."""
        resp = _post(url, headers, body, timeout or self._timeout, stream=True)
        for ev in _sse_lines(resp):
            try:
                piece = extract(ev)
            except Exception:  # noqa: BLE001 — evento con otra estructura
                piece = None
            if piece:
                yield piece

    # ── API pública ──────────────────────────────────────────────────────────────
    def complete(self, system, messages, max_tokens=400, model=None, deep=False,
                 timeout=None) -> str:
        if not self.is_configured():
            raise AIError("Falta la clave de API del proveedor. Configúrala en los ajustes.")
        model = self._resolve_model(model, deep)
        timeout = timeout or self._timeout
        if self._provider == "anthropic":
            return self._anthropic_complete(system, messages, max_tokens, model, timeout)
        if self._provider == "gemini":
            return self._gemini_complete(system, messages, max_tokens, model, timeout)
        return self._openai_complete(system, messages, max_tokens, model, timeout)

    def stream(self, system, messages, max_tokens=400, model=None, deep=False,
               timeout=None):
        if not self.is_configured():
            raise AIError("Falta la clave de API del proveedor. Configúrala en los ajustes.")
        model = self._resolve_model(model, deep)
        timeout = timeout or self._timeout
        if self._provider == "anthropic":
            yield from self._anthropic_stream(system, messages, max_tokens, model, timeout)
        elif self._provider == "gemini":
            yield from self._gemini_stream(system, messages, max_tokens, model, timeout)
        else:
            yield from self._openai_stream(system, messages, max_tokens, model, timeout)

    # ── Anthropic (Claude) ───────────────────────────────────────────────────────
    def _anthropic_headers(self):
        return {"x-api-key": self._key, "anthropic-version": "2023-06-01",
                "content-type": "application/json"}

    def _anthropic_body(self, system, messages, max_tokens, model, stream):
        body = {"model": model, "max_tokens": max_tokens,
                "messages": [{"role": m.get("role", "user"),
                              "content": _anthropic_content(m.get("content", ""))}
                             for m in messages]}
        if system:
            body["system"] = system
        if stream:
            body["stream"] = True
        return body

    def _anthropic_complete(self, system, messages, max_tokens, model, timeout=None):
        out = _post("https://api.anthropic.com/v1/messages", self._anthropic_headers(),
                    self._anthropic_body(system, messages, max_tokens, model, False),
                    timeout or self._timeout)
        try:
            return out["content"][0]["text"]
        except Exception as e:
            raise AIError("Respuesta inesperada de Anthropic.") from e

    def _anthropic_stream(self, system, messages, max_tokens, model, timeout=None):
        yield from self._stream_sse(
            "https://api.anthropic.com/v1/messages", self._anthropic_headers(),
            self._anthropic_body(system, messages, max_tokens, model, True), timeout,
            lambda ev: (ev.get("delta", {}).get("text")
                        if ev.get("type") == "content_block_delta" else None))

    # ── OpenAI / compatible ──────────────────────────────────────────────────────
    def _openai_url(self):
        base = (self._base_url or "https://api.openai.com/v1").rstrip("/")
        return f"{base}/chat/completions"

    def _openai_body(self, system, messages, max_tokens, model, stream):
        msgs = ([{"role": "system", "content": system}] if system else [])
        msgs += [{"role": m.get("role", "user"),
                  "content": _openai_content(m.get("content", ""))} for m in messages]
        body = {"model": model, "messages": msgs, "max_tokens": max_tokens,
                "temperature": 0.3}
        if stream:
            body["stream"] = True
        return body

    def _openai_complete(self, system, messages, max_tokens, model, timeout=None):
        out = _post(self._openai_url(),
                    {"Authorization": f"Bearer {self._key}", "content-type": "application/json"},
                    self._openai_body(system, messages, max_tokens, model, False),
                    timeout or self._timeout)
        try:
            return out["choices"][0]["message"]["content"]
        except Exception as e:
            raise AIError("Respuesta inesperada de la API compatible con OpenAI.") from e

    def _openai_stream(self, system, messages, max_tokens, model, timeout=None):
        yield from self._stream_sse(
            self._openai_url(),
            {"Authorization": f"Bearer {self._key}", "content-type": "application/json"},
            self._openai_body(system, messages, max_tokens, model, True), timeout,
            lambda ev: ev["choices"][0]["delta"].get("content"))

    # ── Google Gemini ────────────────────────────────────────────────────────────
    def _gemini_contents(self, messages):
        # Gemini usa 'user'/'model' y 'parts' (texto y/o inline_data para imágenes)
        out = []
        for m in messages:
            role = "model" if m.get("role") == "assistant" else "user"
            out.append({"role": role, "parts": _gemini_parts(m.get("content", ""))})
        return out

    def _gemini_body(self, system, messages, max_tokens, model=None):
        gen = {"maxOutputTokens": max_tokens, "temperature": 0.3}
        # Gemini 2.5 flash/flash-lite "piensan" por defecto y ese pensamiento CONSUME
        # maxOutputTokens → la respuesta sale truncada o vacía (candidate sin 'parts').
        # thinkingBudget=0 lo desactiva (pro NO permite 0, por eso solo flash*).
        if model and model.lower().startswith("gemini-2.5-flash"):
            gen["thinkingConfig"] = {"thinkingBudget": 0}
        body = {"contents": self._gemini_contents(messages), "generationConfig": gen}
        if system:
            body["system_instruction"] = {"parts": [{"text": system}]}
        return body

    @staticmethod
    def _gemini_text(candidate) -> str:
        """Concatena el texto de TODAS las partes (no solo la primera)."""
        parts = (candidate.get("content", {}) or {}).get("parts", []) or []
        return "".join(p.get("text", "") for p in parts if isinstance(p, dict))

    def _gemini_complete(self, system, messages, max_tokens, model, timeout=None):
        url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
               f"{model}:generateContent?key={self._key}")
        out = _post(url, {"content-type": "application/json"},
                    self._gemini_body(system, messages, max_tokens, model),
                    timeout or self._timeout)
        cands = out.get("candidates") or []
        if not cands:
            fb = (out.get("promptFeedback") or {}).get("blockReason")
            raise AIError(f"Gemini bloqueó la solicitud: {fb}" if fb
                          else "Respuesta inesperada de Gemini.")
        text = self._gemini_text(cands[0])
        if text:
            return text
        # Sin texto: diagnosticar en vez del genérico (el caso típico del truncado).
        reason = cands[0].get("finishReason", "")
        if reason == "MAX_TOKENS":
            raise AIError("Gemini agotó el presupuesto de tokens sin dar la respuesta "
                          "(sube el máximo o usa un modelo con 'thinking' desactivado).")
        if reason == "SAFETY":
            raise AIError("Gemini bloqueó la respuesta por su filtro de seguridad.")
        raise AIError("Respuesta inesperada de Gemini.")

    def _gemini_stream(self, system, messages, max_tokens, model, timeout=None):
        url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
               f"{model}:streamGenerateContent?alt=sse&key={self._key}")
        yield from self._stream_sse(
            url, {"content-type": "application/json"},
            self._gemini_body(system, messages, max_tokens, model), timeout,
            lambda ev: self._gemini_text((ev.get("candidates") or [{}])[0]))
