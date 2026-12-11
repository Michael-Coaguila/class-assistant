"""Tests de los adaptadores puros del cliente LLM (llm_client.py).

Se prueban los constructores de payload y la lógica de configuración/modelo, que no
tocan la red. Las llamadas HTTP (`_post`) no se ejercitan aquí.
"""

import pytest

from class_assistant.llm_client import LLMClient


def _client(**over):
    cfg = {"provider": "openai", "api_key": "k", "base_url": "",
           "model_fast": "fast", "model_deep": "deep"}
    cfg.update(over)
    return LLMClient(cfg)


def test_is_configured_requires_key():
    assert _client(api_key="k").is_configured() is True
    assert _client(api_key="").is_configured() is False


def test_is_configured_local_openai_without_key():
    # Endpoints locales (Ollama/LM Studio) pueden no requerir clave.
    c = _client(api_key="", base_url="http://localhost:11434/v1")
    assert c.is_configured() is True


def test_resolve_model_switches_on_deep():
    c = _client()
    assert c._resolve_model(None, deep=False) == "fast"
    assert c._resolve_model(None, deep=True) == "deep"
    assert c._resolve_model("override", deep=True) == "override"


def test_openai_body_prepends_system_message():
    c = _client()
    body = c._openai_body("SYS", [{"role": "user", "content": "hola"}], 100, "m", False)
    assert body["model"] == "m"
    assert body["messages"][0] == {"role": "system", "content": "SYS"}
    assert body["messages"][1] == {"role": "user", "content": "hola"}
    assert "stream" not in body


def test_openai_body_sets_stream_flag():
    c = _client()
    body = c._openai_body("", [{"role": "user", "content": "x"}], 100, "m", True)
    assert body["stream"] is True


def test_anthropic_body_uses_top_level_system():
    c = _client(provider="anthropic")
    body = c._anthropic_body("SYS", [{"role": "user", "content": "hola"}], 50, "claude", False)
    assert body["system"] == "SYS"
    assert body["messages"] == [{"role": "user", "content": "hola"}]
    assert body["max_tokens"] == 50


def test_gemini_contents_maps_assistant_to_model():
    c = _client(provider="gemini")
    contents = c._gemini_contents([
        {"role": "user", "content": "hola"},
        {"role": "assistant", "content": "qué tal"},
    ])
    assert contents[0]["role"] == "user"
    assert contents[1]["role"] == "model"
    assert contents[1]["parts"][0]["text"] == "qué tal"


# ── Multimodal: content como lista de partes (texto + imagen base64) ────────────
_PARTS = [{"type": "text", "text": "¿Qué muestra esta diapositiva?"},
          {"type": "image", "media_type": "image/jpeg", "data": "QUJD"}]


def test_openai_body_multimodal_image_becomes_data_url():
    c = _client()
    body = c._openai_body("SYS", [{"role": "user", "content": _PARTS}], 100, "m", False)
    content = body["messages"][1]["content"]
    assert content[0] == {"type": "text", "text": "¿Qué muestra esta diapositiva?"}
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"] == "data:image/jpeg;base64,QUJD"


def test_openai_body_plain_str_content_unchanged():
    # El camino de texto NO cambia (retrocompatibilidad con todos los llamadores).
    c = _client()
    body = c._openai_body("", [{"role": "user", "content": "hola"}], 100, "m", False)
    assert body["messages"][0]["content"] == "hola"


def test_anthropic_body_multimodal_uses_base64_source():
    c = _client(provider="anthropic")
    body = c._anthropic_body("", [{"role": "user", "content": _PARTS}], 50, "claude", False)
    content = body["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "¿Qué muestra esta diapositiva?"}
    assert content[1]["source"] == {"type": "base64", "media_type": "image/jpeg",
                                    "data": "QUJD"}


def test_gemini_contents_multimodal_uses_inline_data():
    c = _client(provider="gemini")
    contents = c._gemini_contents([{"role": "user", "content": _PARTS}])
    parts = contents[0]["parts"]
    assert parts[0] == {"text": "¿Qué muestra esta diapositiva?"}
    assert parts[1]["inline_data"] == {"mime_type": "image/jpeg", "data": "QUJD"}


def test_complete_propagates_per_call_timeout(monkeypatch):
    import class_assistant.llm_client as mod
    seen = {}

    def fake_post(url, headers, payload, timeout, stream=False):
        seen["timeout"] = timeout
        return {"choices": [{"message": {"content": "ok"}}]}

    monkeypatch.setattr(mod, "_post", fake_post)
    c = _client()
    c.complete("", [{"role": "user", "content": "x"}], timeout=180)
    assert seen["timeout"] == 180
    c.complete("", [{"role": "user", "content": "x"}])   # sin kwarg → el del constructor
    assert seen["timeout"] == 30


# ── Gemini visión: thinking desactivado en flash, parseo robusto, 429 ────────────
def test_gemini_body_disables_thinking_only_on_flash():
    c = _client(provider="gemini")
    flash = c._gemini_body("", [{"role": "user", "content": "x"}], 1500, "gemini-2.5-flash")
    assert flash["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
    lite = c._gemini_body("", [{"role": "user", "content": "x"}], 1500,
                          "gemini-2.5-flash-lite")
    assert "thinkingConfig" in lite["generationConfig"]
    pro = c._gemini_body("", [{"role": "user", "content": "x"}], 1500, "gemini-2.5-pro")
    assert "thinkingConfig" not in pro["generationConfig"]


def test_gemini_text_concatenates_all_parts():
    c = _client(provider="gemini")
    cand = {"content": {"parts": [{"text": "Hola "}, {"text": "mundo"}]}}
    assert c._gemini_text(cand) == "Hola mundo"
    assert c._gemini_text({"content": {}}) == ""      # sin parts → vacío, sin crash
    assert c._gemini_text({}) == ""


def test_gemini_complete_max_tokens_raises_clear_error(monkeypatch):
    import class_assistant.llm_client as mod
    monkeypatch.setattr(mod, "_post", lambda *a, **k: {
        "candidates": [{"finishReason": "MAX_TOKENS", "content": {"role": "model"}}]})
    c = _client(provider="gemini")
    try:
        c._gemini_complete("", [{"role": "user", "content": "x"}], 100, "gemini-2.5-flash")
        raise AssertionError("debía lanzar AIError")
    except mod.AIError as e:
        assert "presupuesto" in str(e).lower()


def test_gemini_complete_returns_joined_text(monkeypatch):
    import class_assistant.llm_client as mod
    monkeypatch.setattr(mod, "_post", lambda *a, **k: {
        "candidates": [{"content": {"parts": [{"text": "A"}, {"text": "B"}]}}]})
    c = _client(provider="gemini")
    assert c._gemini_complete("", [{"role": "user", "content": "x"}], 100,
                              "gemini-2.5-flash") == ("AB", False)


def test_gemini_complete_marca_el_texto_cortado(monkeypatch):
    import class_assistant.llm_client as mod
    monkeypatch.setattr(mod, "_post", lambda *a, **k: {
        "candidates": [{"finishReason": "MAX_TOKENS",
                        "content": {"parts": [{"text": "a medias"}]}}]})
    c = _client(provider="gemini")
    assert c._gemini_complete("", [{"role": "user", "content": "x"}], 100,
                              "gemini-2.5-flash") == ("a medias", True)


def test_post_translates_429(monkeypatch):
    import io
    import urllib.error

    import class_assistant.llm_client as mod

    def boom(req, timeout=None):
        raise urllib.error.HTTPError("http://x/y", 429, "Too Many", {}, io.BytesIO(b"quota"))

    monkeypatch.setattr(mod.urllib.request, "urlopen", boom)
    try:
        mod._post("http://x/y", {"content-type": "application/json"}, {"a": 1}, 5)
        raise AssertionError("debía lanzar AIError")
    except mod.AIError as e:
        assert "429" in str(e) and "minuto" in str(e).lower()


# ── Modelos que "piensan": el razonamiento gasta el mismo max_tokens ─────────────
_MSG = [{"role": "user", "content": "x"}]


def _choice(content, finish="stop"):
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}]}


def _capture(monkeypatch, replies):
    """Sustituye _post: devuelve `replies` en orden y registra los payloads."""
    import class_assistant.llm_client as mod
    bodies = []

    def fake_post(url, headers, payload, timeout, stream=False):
        bodies.append(payload)
        r = replies[min(len(bodies), len(replies)) - 1]
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(mod, "_post", fake_post)
    return bodies


def test_reasoning_none_viaja_en_el_cuerpo(monkeypatch):
    bodies = _capture(monkeypatch, [_choice("pregunta")])
    assert _client().complete("", _MSG, max_tokens=8, reasoning="none") == "pregunta"
    assert bodies[0]["reasoning_effort"] == "none"


def test_sin_reasoning_no_se_envia_el_parametro(monkeypatch):
    bodies = _capture(monkeypatch, [_choice("ok")])
    _client().complete("", _MSG)
    assert "reasoning_effort" not in bodies[0]


def test_vacio_por_pensar_reintenta_sin_razonamiento(monkeypatch):
    # El modelo gastó el tope pensando: content vacío + finish_reason=length.
    bodies = _capture(monkeypatch, [_choice("", "length"), _choice("respuesta")])
    assert _client().complete("", _MSG) == "respuesta"
    assert "reasoning_effort" not in bodies[0]
    assert bodies[1]["reasoning_effort"] == "none"


def test_vacio_tambien_sin_razonamiento_es_error_legible(monkeypatch):
    import class_assistant.llm_client as mod
    bodies = _capture(monkeypatch, [_choice("", "length")])
    try:
        _client().complete("", _MSG, reasoning="none")
        raise AssertionError("debía lanzar AIError")
    except mod.AIError as e:
        assert "pensando" in str(e)
    assert len(bodies) == 1                       # ya iba sin razonar: no hay 2º intento


def test_vacio_sin_truncado_no_reintenta(monkeypatch):
    import class_assistant.llm_client as mod
    bodies = _capture(monkeypatch, [_choice("", "stop")])
    try:
        _client().complete("", _MSG)
        raise AssertionError("debía lanzar AIError")
    except mod.AIError as e:
        assert "vacío" in str(e)
    assert len(bodies) == 1


def test_proveedor_que_rechaza_reasoning_effort_se_recuerda(monkeypatch):
    import class_assistant.llm_client as mod
    rechazo = mod.AIError("La API respondió 400. Unrecognized request argument: "
                          "reasoning_effort", status=400)
    bodies = _capture(monkeypatch, [rechazo, _choice("ok"), _choice("ok")])
    c = _client()
    assert c.complete("", _MSG, reasoning="none") == "ok"
    assert "reasoning_effort" in bodies[0] and "reasoning_effort" not in bodies[1]
    c.complete("", _MSG, reasoning="none")        # siguiente llamada: ya ni lo intenta
    assert "reasoning_effort" not in bodies[2]


def test_otro_400_no_se_confunde_con_el_de_reasoning(monkeypatch):
    import class_assistant.llm_client as mod
    bodies = _capture(monkeypatch, [mod.AIError("La API respondió 400. Model Not Exist",
                                                status=400)])
    try:
        _client().complete("", _MSG, reasoning="none")
        raise AssertionError("debía propagar el 400")
    except mod.AIError as e:
        assert "Model Not Exist" in str(e)
    assert len(bodies) == 1


# ── Respuestas largas: continuar lo que el proveedor cortó ───────────────────────

def test_complete_long_une_las_continuaciones(monkeypatch):
    bodies = _capture(monkeypatch, [_choice("Primera parte, ", "length"),
                                    _choice("segunda parte.", "stop")])
    text, truncated = _client().complete_long("", _MSG, max_tokens=50)
    assert (text, truncated) == ("Primera parte, segunda parte.", False)
    # La 2ª petición lleva lo ya escrito como turno del asistente y pide continuar.
    seguimiento = bodies[1]["messages"]
    assert seguimiento[-2] == {"role": "assistant", "content": "Primera parte, "}
    assert "Continúa" in seguimiento[-1]["content"]


def test_complete_long_sin_corte_hace_una_sola_peticion(monkeypatch):
    bodies = _capture(monkeypatch, [_choice("Todo.", "stop")])
    assert _client().complete_long("", _MSG) == ("Todo.", False)
    assert len(bodies) == 1


def test_complete_long_avisa_si_no_llega_al_final(monkeypatch):
    bodies = _capture(monkeypatch, [_choice("más ", "length")])
    text, truncated = _client().complete_long("", _MSG, max_continuations=2)
    assert truncated is True and text == "más más más "
    assert len(bodies) == 3


def test_anthropic_complete_marca_el_corte(monkeypatch):
    import class_assistant.llm_client as mod
    monkeypatch.setattr(mod, "_post", lambda *a, **k: {
        "content": [{"text": "a medias"}], "stop_reason": "max_tokens"})
    assert _client(provider="anthropic")._call("", _MSG, 10, None, False, None, None) == (
        "a medias", True)


# ── Streaming: el generador devuelve si la respuesta quedó cortada ──────────────

def _sse(*events):
    """Respuesta SSE falsa: iterable de líneas 'data: {...}' con close()."""
    import json

    class _R:
        def __iter__(self):
            return iter([f"data: {json.dumps(e)}\n".encode() for e in events]
                        + [b"data: [DONE]\n"])

        def close(self):
            pass

    return _R()


def _delta(content=None, finish=None):
    return {"choices": [{"delta": ({"content": content} if content else {}),
                         "finish_reason": finish}]}


def _drain(gen):
    """Consume un generador → (trozos, valor de retorno)."""
    parts = []
    while True:
        try:
            parts.append(next(gen))
        except StopIteration as stop:
            return parts, stop.value


def test_stream_devuelve_false_si_termina_normal(monkeypatch):
    _capture(monkeypatch, [_sse(_delta("Hola "), _delta("mundo"), _delta(finish="stop"))])
    assert _drain(_client().stream("", _MSG)) == (["Hola ", "mundo"], False)


def test_stream_devuelve_true_si_se_corta_por_longitud(monkeypatch):
    _capture(monkeypatch, [_sse(_delta("Hola"), _delta(finish="length"))])
    assert _drain(_client().stream("", _MSG)) == (["Hola"], True)


def test_stream_reabre_sin_razonamiento_si_no_llego_texto(monkeypatch):
    # 1er flujo: solo razonamiento y corte por longitud (nada que mostrar). Reabrir es
    # seguro porque aún no se enseñó ni un carácter.
    bodies = _capture(monkeypatch, [
        _sse({"choices": [{"delta": {"reasoning_content": "pensando…"},
                           "finish_reason": None}]}, _delta(finish="length")),
        _sse(_delta("Respuesta."), _delta(finish="stop"))])
    assert _drain(_client().stream("", _MSG)) == (["Respuesta."], False)
    assert bodies[1]["reasoning_effort"] == "none"


def test_stream_no_reabre_si_ya_mostro_texto(monkeypatch):
    bodies = _capture(monkeypatch, [_sse(_delta("Medio"), _delta(finish="length"))])
    _drain(_client().stream("", _MSG))
    assert len(bodies) == 1                       # reabrir duplicaría lo ya mostrado


def test_stream_anthropic_detecta_max_tokens(monkeypatch):
    _capture(monkeypatch, [_sse(
        {"type": "content_block_delta", "delta": {"text": "Hola"}},
        {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}})])
    assert _drain(_client(provider="anthropic").stream("", _MSG)) == (["Hola"], True)


# ── Presupuesto de material según el proveedor ──────────────────────────────────

def test_presupuesto_de_contexto_depende_del_proveedor():
    deepseek = _client(base_url="https://api.deepseek.com").context_budget_chars()
    local = _client(base_url="http://localhost:11434/v1").context_budget_chars()
    otro = _client(provider="anthropic").context_budget_chars()
    assert local < otro < deepseek                # contexto pequeño < sin caché < 1M + caché


# ── ¿El modelo rápido ve imágenes? (decide a quién se manda una captura) ─────────

def test_supports_images_por_proveedor():
    assert _client(provider="anthropic").supports_images() is True
    assert _client(provider="gemini").supports_images() is True
    assert _client(base_url="").supports_images() is True                    # OpenAI
    assert _client(base_url="https://api.deepseek.com",
                   model_fast="deepseek-v4-flash").supports_images() is True
    assert _client(base_url="https://api.deepseek.com",
                   model_fast="deepseek-v4-pro").supports_images() is False  # Pro no ve
    assert _client(base_url="http://localhost:11434/v1").supports_images() is False
    assert _client(api_key="").supports_images() is False                    # sin configurar



# ── Respaldo ante caídas del proveedor principal (FailoverLLM) ───────────────────

class _Proveedor:
    """Cliente falso: responde `reply` o lanza `fail` (AIError); cuenta llamadas."""

    def __init__(self, reply="ok", fail=None, configured=True, pieces=None, fail_after=None):
        self.reply, self.fail, self.configured = reply, fail, configured
        self.pieces = pieces if pieces is not None else [reply]
        self.fail_after = fail_after
        self.calls = 0

    def is_configured(self):
        return self.configured

    def context_budget_chars(self):
        return 1234

    def supports_images(self):
        return True

    def complete(self, system, messages, **kw):
        self.calls += 1
        if self.fail is not None:
            raise self.fail
        return self.reply

    def complete_long(self, system, messages, **kw):
        return self.complete(system, messages, **kw), False

    def stream(self, system, messages, **kw):
        self.calls += 1
        for n, piece in enumerate(self.pieces):
            if self.fail is not None and (self.fail_after is None or n >= self.fail_after):
                raise self.fail
            yield piece
        return False


def _caido():
    import class_assistant.llm_client as mod
    return mod.AIError("El servicio de IA está saturado o caído ahora mismo (503).",
                       status=503, transient=True)


class _Reloj:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_si_el_principal_cae_responde_el_respaldo():
    from class_assistant.llm_client import FailoverLLM
    main, backup = _Proveedor(fail=_caido()), _Proveedor("desde Gemini")
    llm = FailoverLLM(main, backup)
    assert llm.complete("s", _MSG) == "desde Gemini"
    assert llm.failovers == 1


def test_durante_la_caida_se_va_directo_al_respaldo_y_luego_se_vuelve():
    from class_assistant.llm_client import FailoverLLM
    reloj = _Reloj()
    main, backup = _Proveedor(fail=_caido()), _Proveedor("respaldo")
    llm = FailoverLLM(main, backup, cooldown_s=120, clock=reloj)
    llm.complete("s", _MSG)
    llm.complete("s", _MSG)
    assert main.calls == 1                    # no se le espera otra vez en plena caída
    reloj.t += 121
    main.fail = None
    assert llm.complete("s", _MSG) == "ok"    # pasado el rato, se vuelve al principal
    assert main.calls == 2


def test_un_error_de_la_peticion_no_cambia_de_proveedor():
    import class_assistant.llm_client as mod
    from class_assistant.llm_client import FailoverLLM
    clave_mala = mod.AIError("La API respondió 401.", status=401)
    main, backup = _Proveedor(fail=clave_mala), _Proveedor("respaldo")
    with pytest.raises(mod.AIError, match="401"):
        FailoverLLM(main, backup).complete("s", _MSG)
    assert backup.calls == 0


def test_sin_respaldo_configurado_se_ve_el_error_del_principal():
    import class_assistant.llm_client as mod
    from class_assistant.llm_client import FailoverLLM
    llm = FailoverLLM(_Proveedor(fail=_caido()), _Proveedor(configured=False))
    assert llm.has_backup is False
    with pytest.raises(mod.AIError, match="saturado"):
        llm.complete("s", _MSG)


def test_si_tambien_falla_el_respaldo_se_ve_su_error():
    import class_assistant.llm_client as mod
    from class_assistant.llm_client import FailoverLLM
    limite = mod.AIError("Límite de peticiones alcanzado (429).", status=429, transient=True)
    with pytest.raises(mod.AIError, match="429"):
        FailoverLLM(_Proveedor(fail=_caido()), _Proveedor(fail=limite)).complete("s", _MSG)


def test_streaming_pasa_al_respaldo_si_aun_no_se_mostro_nada():
    from class_assistant.llm_client import FailoverLLM
    main = _Proveedor(fail=_caido(), pieces=["x"])
    backup = _Proveedor(pieces=["Hola ", "mundo"])
    assert list(FailoverLLM(main, backup).stream("s", _MSG)) == ["Hola ", "mundo"]


def test_streaming_cortado_a_medias_no_se_duplica_con_el_respaldo():
    import class_assistant.llm_client as mod
    from class_assistant.llm_client import FailoverLLM
    main = _Proveedor(fail=_caido(), pieces=["Hola ", "mundo"], fail_after=1)
    backup = _Proveedor(pieces=["NO"])
    got = []
    with pytest.raises(mod.AIError):
        for piece in FailoverLLM(main, backup).stream("s", _MSG):
            got.append(piece)
    assert got == ["Hola "] and backup.calls == 0


def test_el_respaldo_se_comporta_como_el_principal():
    from class_assistant.llm_client import FailoverLLM
    llm = FailoverLLM(_Proveedor(), _Proveedor())
    assert llm.is_configured() and llm.supports_images()
    assert llm.context_budget_chars() == 1234
    assert llm.complete_long("s", _MSG) == ("ok", False)


def test_corte_del_flujo_a_mitad_es_error_legible(monkeypatch):

    class _Roto:
        def __iter__(self):
            yield b'data: {"choices":[{"delta":{"content":"Hola"}}]}\n'
            raise TimeoutError("The read operation timed out")

        def close(self):
            pass

    _capture(monkeypatch, [_Roto()])
    import class_assistant.llm_client as mod
    got = []
    with pytest.raises(mod.AIError, match="Se cortó") as info:
        for piece in _client().stream("", _MSG):
            got.append(piece)
    assert got == ["Hola"] and info.value.transient is True


# ── Servidor saturado que solo manda «keep-alive» (DeepSeek, 2026-10-14) ─────────

class _SoloKeepAlive:
    """Flujo que acepta la petición y luego solo manda líneas de mantenimiento."""

    def __init__(self, reloj):
        self._reloj = reloj

    def __iter__(self):
        for _ in range(100):
            self._reloj.t += 12          # una cada 12 s, como DeepSeek saturado
            yield b": keep-alive\n"

    def close(self):
        pass


def test_solo_keep_alive_no_deja_la_respuesta_colgada(monkeypatch):
    import class_assistant.llm_client as mod
    reloj = _Reloj()
    monkeypatch.setattr(mod.time, "monotonic", reloj)
    _capture(monkeypatch, [_SoloKeepAlive(reloj)])
    with pytest.raises(mod.AIError, match="saturado") as info:
        list(_client().stream("", _MSG, timeout=12))
    assert info.value.transient is True
    assert reloj.t - 1000.0 <= 36        # se rinde al rebasar el plazo, no a los 100 avisos


def test_respuesta_sin_streaming_que_solo_manda_lineas_vacias(monkeypatch):
    import class_assistant.llm_client as mod
    reloj = _Reloj()
    monkeypatch.setattr(mod.time, "monotonic", reloj)

    class _Vacias:
        def readline(self):
            reloj.t += 5
            return b"\n"

    with pytest.raises(mod.AIError, match="saturado"):
        mod._read_body(_Vacias(), 12)


def test_lineas_vacias_previas_no_rompen_una_respuesta_normal():
    import io

    import class_assistant.llm_client as mod
    body = io.BytesIO(b'\n\n{"choices": [{"message": {"content": "hola"}}]}')
    assert mod._read_body(body, 12).strip().startswith('{"choices"')



def test_un_flujo_que_termina_sin_texto_pasa_al_respaldo():
    # DeepSeek saturado puede cerrar la conexión tras tenerla en espera, sin contenido:
    # antes salía «El modelo de visión no devolvió explicación».
    from class_assistant.llm_client import FailoverLLM
    main = _Proveedor(pieces=[])
    backup = _Proveedor(pieces=["desde ", "Gemini"])
    llm = FailoverLLM(main, backup)
    assert list(llm.stream("s", _MSG)) == ["desde ", "Gemini"]
    assert llm.failovers == 1


def test_sin_respaldo_un_flujo_vacio_se_entrega_tal_cual():
    from class_assistant.llm_client import FailoverLLM
    assert list(FailoverLLM(_Proveedor(pieces=[])).stream("s", _MSG)) == []
