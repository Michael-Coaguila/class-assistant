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

Modelos que "piensan" (`reasoning=`): en DeepSeek V4, o-series, etc. el razonamiento
previo CONSUME el mismo `max_tokens` que la respuesta. Con un tope pequeño el modelo se
queda sin sitio para contestar (vacío o cortado a media frase). Por eso cada llamada
elige: `reasoning="none"` (apagado: tareas en vivo, cortas), "low"/"high"/"max", o
None (lo que traiga el proveedor). Y por eso el truncado nunca es silencioso:
`complete_long` continúa la respuesta cortada y `stream` informa al terminar.
"""

import json
import logging
import random
import socket
import time
import urllib.error
import urllib.request

_log = logging.getLogger(__name__)

# Reintentos de red: 3 intentos con backoff exponencial + jitter (~0.5 / 1 / 2 s).
# Solo errores transitorios; los 4xx de auth/parámetros fallan a la primera.
_RETRY_ATTEMPTS = 3
_RETRY_BASE_S = 0.5


# Turno que se añade para que el modelo siga una respuesta cortada por max_tokens.
_CONTINUE_PROMPT = ("Continúa EXACTAMENTE donde te quedaste: no repitas nada de lo ya "
                    "escrito ni añadas introducción o cierre nuevos.")

_THINKING_EXHAUSTED = ("El modelo agotó su presupuesto de tokens pensando y no llegó a "
                       "responder. Reinténtalo o usa un modelo sin razonamiento.")


class AIError(Exception):
    """Error legible para mostrar al usuario. `status` = código HTTP si lo hubo.
    `transient` = fallo del SERVICIO (caído, saturado, sin red, no contesta), no de la
    petición: otro proveedor podría responderla (ver FailoverLLM)."""

    def __init__(self, message, status=None, transient=False):
        super().__init__(message)
        self.status = status
        self.transient = transient


# ── Transporte ───────────────────────────────────────────────────────────────────
def _is_timeout(exc) -> bool:
    if isinstance(exc, urllib.error.URLError):
        exc = exc.reason
    return isinstance(exc, (socket.timeout, TimeoutError))


def _retryable(exc) -> bool:
    """Transitorios rápidos: red caída, 429 y 5xx. Los demás 4xx (clave mala, modelo
    inexistente…) no: reintentarlos solo repite el mismo fallo. Un TIMEOUT tampoco: ya
    costó la espera entera, y repetirla tres veces dejaba al alumno casi un minuto
    esperando en plena clase (mejor pasar al proveedor de respaldo)."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or exc.code >= 500
    if _is_timeout(exc):
        return False
    return isinstance(exc, OSError)   # URLError (sin conexión) es OSError


def _to_ai_error(e) -> AIError:
    if isinstance(e, urllib.error.HTTPError):
        body = ""
        try:
            body = e.read().decode("utf-8", "ignore")[:300]
        except Exception:
            pass
        if e.code == 429:
            return AIError("Límite de peticiones alcanzado (429). Espera ~1 minuto y "
                           "reintenta.", status=429, transient=True)
        if e.code >= 500:
            return AIError(f"El servicio de IA está saturado o caído ahora mismo ({e.code}). "
                           f"Reintenta en un momento.", status=e.code, transient=True)
        return AIError(f"La API respondió {e.code}. {body}", status=e.code)
    if _is_timeout(e):
        return AIError("El servicio de IA no respondió a tiempo.", transient=True)
    if isinstance(e, urllib.error.URLError):
        return AIError(f"No se pudo conectar con la API: {e.reason}", transient=True)
    return AIError(f"Error llamando a la API: {e}", transient=isinstance(e, OSError))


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
                return json.loads(_read_body(resp, timeout))
        except AIError:
            raise   # el servidor no llegó a responder (ver _read_body): no reintentar
        except Exception as e:
            last = e
            if not _retryable(e):
                break
    raise _to_ai_error(last) from last


_NO_CONTENT = "El servicio de IA está saturado: aceptó la petición pero no empezó a responder."


def _read_body(resp, deadline_s):
    """Cuerpo de una respuesta sin streaming. Un servidor saturado puede mandar líneas
    vacías para mantener viva la conexión mientras la petición espera turno: eso no
    hace saltar el timeout del socket, así que aquí se le pone un plazo propio."""
    if not hasattr(resp, "readline"):
        return resp.read().decode("utf-8")
    start = time.monotonic()
    while True:
        line = resp.readline()
        if not line:
            return b"".decode("utf-8")
        if line.strip():
            return (line + resp.read()).decode("utf-8")
        if deadline_s and time.monotonic() - start > deadline_s:
            raise AIError(_NO_CONTENT, transient=True)


def _sse_lines(resp, stall_s=None):
    """Itera los payloads JSON de un flujo SSE (líneas 'data: {...}').

    `stall_s`: plazo máximo sin recibir DATOS. Las líneas de mantenimiento
    («: keep-alive», vacías) no cuentan: con el servidor saturado, DeepSeek manda una
    cada 12 s indefinidamente y, como siempre llega algo, el timeout del socket no
    salta nunca — la app se quedaba esperando sin fin."""
    last_data = time.monotonic()
    try:
        for raw in resp:
            line = raw.decode("utf-8", "ignore").strip()
            if not line or not line.startswith("data:"):
                if stall_s and time.monotonic() - last_data > stall_s:
                    raise AIError(_NO_CONTENT, transient=True)
                continue
            last_data = time.monotonic()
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
        # Se pone a True si el endpoint rechaza `reasoning_effort` (API estricta con un
        # modelo sin razonamiento): a partir de ahí el parámetro deja de enviarse.
        self._reasoning_unsupported = False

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

    def context_budget_chars(self) -> int:
        """Cuánto material del curso es razonable mandar en CADA petición (caracteres).

        Depende de la ventana de contexto y del precio de la entrada repetida:
          · DeepSeek: 1M de tokens de contexto y caché de prefijo automática (la
            entrada repetida cuesta ~2 % del precio) → cabe el material entero.
          · Endpoint local (Ollama, LM Studio): contextos típicos de 4-8k tokens.
          · Resto (sin caché implícita): un punto medio que no dispare el coste."""
        host = self._base_url.lower()
        if self._provider == "openai" and ("localhost" in host or "127.0.0.1" in host):
            return 12_000
        if "deepseek" in host:
            return 300_000
        return 60_000

    def supports_images(self) -> bool:
        """¿El modelo rápido configurado acepta imágenes? Solo se afirma de lo que se
        sabe: Claude y Gemini sí; de las APIs compatibles con OpenAI, la de OpenAI y
        DeepSeek-Flash (medido el 2026-10-13: responde a una captura en ~1,3 s; el
        modelo Pro no ve imágenes). De cualquier otro endpoint no se presupone."""
        if not self.is_configured():
            return False
        if self._provider in ("anthropic", "gemini"):
            return True
        host = self._base_url.lower()
        if "deepseek" in host:
            return "flash" in self._model_fast.lower()
        return not host or "api.openai.com" in host

    def _resolve_model(self, model, deep):
        if model:
            return model
        return self._model_deep if deep else self._model_fast

    def _stream_sse(self, resp, extract, finish=None, stall_s=None):
        """Bucle de streaming común a los tres proveedores: recorre el flujo SSE ya
        abierto y cede los trozos de texto que `extract` saque de cada evento. Eventos
        sin texto o con otra forma (pings, metadatos) se ignoran sin romper el flujo.

        Devuelve (vía `yield from`) la tupla (razón_de_fin, emitió_texto): `finish`
        extrae de cada evento la razón de parada del proveedor ("length",
        "max_tokens"…) para que el llamador sepa si la respuesta quedó CORTADA.

        Los `_complete` NO se unifican a propósito: el de Gemini diagnostica truncados
        y bloqueos de seguridad que los otros no tienen; forzarlos a un molde común
        los haría menos claros."""
        reason, yielded = None, False
        try:
            for ev in _sse_lines(resp, stall_s=stall_s or self._timeout):
                try:
                    piece = extract(ev)
                except Exception:  # noqa: BLE001 — evento con otra estructura
                    piece = None
                if piece:
                    yielded = True
                    yield piece
                if finish is not None:
                    try:
                        reason = finish(ev) or reason
                    except Exception:  # noqa: BLE001, S110 — evento sin razón de fin
                        pass
        except OSError as e:
            # Corte o silencio del servidor a mitad del flujo: error legible (y
            # transitorio, para que el respaldo pueda tomar el relevo si aún no se
            # mostró nada) en vez de un «Error inesperado» crudo del socket.
            raise AIError("Se cortó la respuesta del servicio de IA.", transient=True) from e
        return reason, yielded

    # ── API pública ──────────────────────────────────────────────────────────────
    def _call(self, system, messages, max_tokens, model, deep, timeout, reasoning):
        """Una petición sin streaming → (texto, truncado). `truncado` = el proveedor
        cortó la respuesta por max_tokens (hay texto, pero incompleto)."""
        if not self.is_configured():
            raise AIError("Falta la clave de API del proveedor. Configúrala en los ajustes.")
        model = self._resolve_model(model, deep)
        timeout = timeout or self._timeout
        if self._provider == "anthropic":
            return self._anthropic_complete(system, messages, max_tokens, model, timeout)
        if self._provider == "gemini":
            return self._gemini_complete(system, messages, max_tokens, model, timeout)
        return self._openai_complete(system, messages, max_tokens, model, timeout, reasoning)

    def complete(self, system, messages, max_tokens=400, model=None, deep=False,
                 timeout=None, reasoning=None) -> str:
        return self._call(system, messages, max_tokens, model, deep, timeout, reasoning)[0]

    def complete_long(self, system, messages, max_tokens=8000, model=None, deep=False,
                      timeout=None, reasoning=None, max_continuations=2):
        """Como `complete`, pero para textos LARGOS (resumen de la clase): si la
        respuesta se corta por max_tokens, pide al modelo que continúe donde se quedó
        y une los trozos. Devuelve (texto, truncado): `truncado` solo es True si ni
        con las continuaciones se llegó al final."""
        parts: list = []
        msgs = list(messages)
        for _ in range(max_continuations + 1):
            text, truncated = self._call(system, msgs, max_tokens, model, deep, timeout,
                                         reasoning)
            parts.append(text)
            if not truncated:
                return "".join(parts), False
            msgs = list(messages) + [{"role": "assistant", "content": "".join(parts)},
                                     {"role": "user", "content": _CONTINUE_PROMPT}]
        return "".join(parts), True

    def stream(self, system, messages, max_tokens=400, model=None, deep=False,
               timeout=None, reasoning=None):
        """Generador de trozos de texto. Su valor de retorno (accesible con
        `truncado = yield from client.stream(...)`) indica si la respuesta se cortó
        por max_tokens."""
        if not self.is_configured():
            raise AIError("Falta la clave de API del proveedor. Configúrala en los ajustes.")
        model = self._resolve_model(model, deep)
        timeout = timeout or self._timeout
        if self._provider == "anthropic":
            return (yield from self._anthropic_stream(system, messages, max_tokens, model,
                                                      timeout))
        if self._provider == "gemini":
            return (yield from self._gemini_stream(system, messages, max_tokens, model,
                                                   timeout))
        return (yield from self._openai_stream(system, messages, max_tokens, model,
                                               timeout, reasoning))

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
            return out["content"][0]["text"], out.get("stop_reason") == "max_tokens"
        except Exception as e:
            raise AIError("Respuesta inesperada de Anthropic.") from e

    def _anthropic_stream(self, system, messages, max_tokens, model, timeout=None):
        resp = _post("https://api.anthropic.com/v1/messages", self._anthropic_headers(),
                     self._anthropic_body(system, messages, max_tokens, model, True),
                     timeout or self._timeout, stream=True)
        reason, _ = yield from self._stream_sse(
            resp,
            lambda ev: (ev.get("delta", {}).get("text")
                        if ev.get("type") == "content_block_delta" else None),
            lambda ev: (ev.get("delta", {}).get("stop_reason")
                        if ev.get("type") == "message_delta" else None),
            stall_s=timeout)
        return reason == "max_tokens"

    # ── OpenAI / compatible ──────────────────────────────────────────────────────
    def _openai_url(self):
        base = (self._base_url or "https://api.openai.com/v1").rstrip("/")
        return f"{base}/chat/completions"

    def _openai_body(self, system, messages, max_tokens, model, stream,
                     reasoning_effort=None):
        msgs = ([{"role": "system", "content": system}] if system else [])
        msgs += [{"role": m.get("role", "user"),
                  "content": _openai_content(m.get("content", ""))} for m in messages]
        body = {"model": model, "messages": msgs, "max_tokens": max_tokens,
                "temperature": 0.3}
        if reasoning_effort:
            body["reasoning_effort"] = reasoning_effort
        if stream:
            body["stream"] = True
        return body

    def _openai_post(self, body, timeout, stream=False):
        """POST al endpoint de chat. Si el proveedor rechaza `reasoning_effort` (400 de
        una API estricta con un modelo que no razona), lo recuerda y reintenta sin él:
        el parámetro es una optimización, nunca debe tumbar la petición."""
        headers = {"Authorization": f"Bearer {self._key}", "content-type": "application/json"}
        if self._reasoning_unsupported:
            body = {k: v for k, v in body.items() if k != "reasoning_effort"}
        try:
            return _post(self._openai_url(), headers, body, timeout or self._timeout,
                         stream=stream)
        except AIError as e:
            if ("reasoning_effort" not in body or e.status != 400
                    or "reasoning" not in str(e).lower()):
                raise
            _log.info("LLM: el endpoint no acepta reasoning_effort; se omite.")
            self._reasoning_unsupported = True
            body = {k: v for k, v in body.items() if k != "reasoning_effort"}
            return _post(self._openai_url(), headers, body, timeout or self._timeout,
                         stream=stream)

    @staticmethod
    def _efforts(reasoning):
        """Secuencia de intentos: el esfuerzo pedido y, si el modelo se queda SIN
        responder por gastar el presupuesto pensando, una segunda vuelta con el
        razonamiento apagado (un éxito vacío es un fallo silencioso)."""
        return (reasoning,) if reasoning == "none" else (reasoning, "none")

    def _openai_complete(self, system, messages, max_tokens, model, timeout=None,
                         reasoning=None):
        for effort in self._efforts(reasoning):
            out = self._openai_post(
                self._openai_body(system, messages, max_tokens, model, False, effort), timeout)
            try:
                choice = (out.get("choices") or [{}])[0]
                text = (choice.get("message") or {}).get("content") or ""
            except Exception as e:
                raise AIError("Respuesta inesperada de la API compatible con OpenAI.") from e
            cut = choice.get("finish_reason") == "length"
            if text.strip():
                return text, cut
            if not cut:
                raise AIError("La API respondió vacío.")
            # vacío + length: se fue todo en razonamiento → siguiente intento sin él
        raise AIError(_THINKING_EXHAUSTED)

    def _openai_stream(self, system, messages, max_tokens, model, timeout=None,
                       reasoning=None):
        for effort in self._efforts(reasoning):
            # Reabrir el flujo es seguro SOLO porque aún no se mostró ni un carácter:
            # el reintento ocurre cuando el modelo pensó hasta agotar el presupuesto.
            resp = self._openai_post(
                self._openai_body(system, messages, max_tokens, model, True, effort),
                timeout, stream=True)
            reason, yielded = yield from self._stream_sse(
                resp,
                lambda ev: (ev["choices"][0].get("delta") or {}).get("content"),
                lambda ev: ev["choices"][0].get("finish_reason"),
                stall_s=timeout)
            if yielded or reason != "length":
                return reason == "length"
        raise AIError(_THINKING_EXHAUSTED)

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
        reason = cands[0].get("finishReason", "")
        if text:
            return text, reason == "MAX_TOKENS"
        # Sin texto: diagnosticar en vez del genérico (el caso típico del truncado).
        if reason == "MAX_TOKENS":
            raise AIError("Gemini agotó el presupuesto de tokens sin dar la respuesta "
                          "(sube el máximo o usa un modelo con 'thinking' desactivado).")
        if reason == "SAFETY":
            raise AIError("Gemini bloqueó la respuesta por su filtro de seguridad.")
        raise AIError("Respuesta inesperada de Gemini.")

    def _gemini_stream(self, system, messages, max_tokens, model, timeout=None):
        url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
               f"{model}:streamGenerateContent?alt=sse&key={self._key}")
        resp = _post(url, {"content-type": "application/json"},
                     self._gemini_body(system, messages, max_tokens, model),
                     timeout or self._timeout, stream=True)
        reason, _ = yield from self._stream_sse(
            resp,
            lambda ev: self._gemini_text((ev.get("candidates") or [{}])[0]),
            lambda ev: (ev.get("candidates") or [{}])[0].get("finishReason"),
            stall_s=timeout)
        return reason == "MAX_TOKENS"


# ── Respaldo ante caídas del proveedor ───────────────────────────────────────────
# Tras un fallo del principal, durante cuánto se va directo al de respaldo: en plena
# caída, cada petición esperaría su timeout antes de rendirse.
_FAILOVER_COOLDOWN_S = 120.0


class FailoverLLM:
    """LLM principal con otro de RESPALDO para cuando su servicio falla (caído,
    saturado, sin respuesta). Misma interfaz que LLMClient.

    El 2026-10-14 DeepSeek tuvo una caída («Service is too busy», 503) en mitad de una
    clase y la app se quedó sin respuestas justo cuando hacían falta. Ahora una petición
    que falla por el SERVICIO se repite con el de respaldo (el de visión del usuario:
    Gemini) y, durante unos minutos, las siguientes van directas a él. Los fallos de la
    PETICIÓN (clave mala, parámetro rechazado) no se reintentan: fallarían igual.

    En streaming solo se cambia de proveedor si aún no se mostró texto (duplicaría)."""

    def __init__(self, primary, backup=None, cooldown_s=_FAILOVER_COOLDOWN_S,
                 clock=time.monotonic):
        self._primary = primary
        self._backup = backup if backup is not None and backup.is_configured() else None
        self._cooldown_s = cooldown_s
        self._clock = clock
        self._primary_down_until = 0.0
        self.failovers = 0      # veces que respondió el de respaldo (la UI avisa)

    # ── delegados ──
    def is_configured(self) -> bool:
        return self._primary.is_configured()

    def context_budget_chars(self) -> int:
        return self._primary.context_budget_chars()

    def supports_images(self) -> bool:
        return self._primary.supports_images()

    @property
    def has_backup(self) -> bool:
        return self._backup is not None

    def _order(self):
        if self._backup is None:
            return [self._primary]
        if self._clock() < self._primary_down_until:
            return [self._backup, self._primary]
        return [self._primary, self._backup]

    def _failed(self, client, error, is_last) -> bool:
        """Registra el fallo; True si hay que re-lanzarlo (no hay a quién pasar)."""
        if not getattr(error, "transient", False) or is_last:
            return True
        if client is self._primary:
            self._primary_down_until = self._clock() + self._cooldown_s
            _log.warning("LLM principal sin servicio (%s): respondo con el de respaldo.", error)
        return False

    def _succeeded(self, client):
        if client is self._primary:
            self._primary_down_until = 0.0
        else:
            self.failovers += 1

    def _run(self, method, *args, **kwargs):
        order = self._order()
        for n, client in enumerate(order):
            try:
                result = getattr(client, method)(*args, **kwargs)
            except AIError as e:
                if self._failed(client, e, n == len(order) - 1):
                    raise
                continue
            self._succeeded(client)
            return result

    def complete(self, system, messages, **kwargs):
        return self._run("complete", system, messages, **kwargs)

    def complete_long(self, system, messages, **kwargs):
        return self._run("complete_long", system, messages, **kwargs)

    def stream(self, system, messages, **kwargs):
        order = self._order()
        for n, client in enumerate(order):
            gen = client.stream(system, messages, **kwargs)
            yielded = False
            try:
                while True:
                    try:
                        piece = next(gen)
                    except StopIteration as stop:
                        if not yielded and n < len(order) - 1:
                            # Terminó SIN texto (el servidor cerró tras tenerla en
                            # espera): para el alumno es un fallo, no una respuesta.
                            raise AIError("El servicio de IA cerró la respuesta sin "
                                          "contenido.", transient=True) from None
                        self._succeeded(client)
                        return stop.value
                    yielded = True
                    yield piece
            except AIError as e:
                if yielded or self._failed(client, e, n == len(order) - 1):
                    raise
