"""Tests de los adaptadores puros del cliente LLM (llm_client.py).

Se prueban los constructores de payload y la lógica de configuración/modelo, que no
tocan la red. Las llamadas HTTP (`_post`) no se ejercitan aquí.
"""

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
                              "gemini-2.5-flash") == "AB"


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
