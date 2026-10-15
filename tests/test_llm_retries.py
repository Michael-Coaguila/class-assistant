"""Tests de los reintentos de red de llm_client._post (sin red real, sin dormir)."""

import io
import json
import urllib.error

import pytest

import class_assistant.llm_client as mod
from class_assistant.llm_client import AIError


class _Resp:
    """Respuesta HTTP mínima (context manager con .read())."""

    def __init__(self, payload):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _http_error(code):
    return urllib.error.HTTPError("https://x", code, "err", {}, io.BytesIO(b"detalle"))


@pytest.fixture()
def sin_dormir(monkeypatch):
    """Anula el backoff real y registra cuántas esperas hubo."""
    esperas = []
    monkeypatch.setattr(mod.time, "sleep", esperas.append)
    return esperas


def test_reintenta_5xx_y_recupera(monkeypatch, sin_dormir):
    llamadas = []

    def fake_urlopen(req, timeout=None):
        llamadas.append(1)
        if len(llamadas) < 3:
            raise _http_error(500)
        return _Resp({"ok": True})

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    assert mod._post("https://x", {}, {}, 5) == {"ok": True}
    assert len(llamadas) == 3
    assert len(sin_dormir) == 2          # un backoff antes de cada reintento


def test_no_reintenta_4xx_de_auth(monkeypatch, sin_dormir):
    llamadas = []

    def fake_urlopen(req, timeout=None):
        llamadas.append(1)
        raise _http_error(401)

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIError, match="401"):
        mod._post("https://x", {}, {}, 5)
    assert len(llamadas) == 1            # una clave mala no mejora reintentando


def test_agotar_reintentos_da_error_legible(monkeypatch, sin_dormir):
    llamadas = []

    def fake_urlopen(req, timeout=None):
        llamadas.append(1)
        raise urllib.error.URLError("red caída")

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIError, match="No se pudo conectar"):
        mod._post("https://x", {}, {}, 5)
    assert len(llamadas) == mod._RETRY_ATTEMPTS


def test_streaming_reintenta_solo_la_conexion(monkeypatch, sin_dormir):
    """En streaming, el reintento cubre el establecimiento: si la conexión cae a la
    segunda va, la tercera entrega el response SIN consumirlo (eso es del llamador)."""
    llamadas = []
    resp = _Resp({"ok": True})

    def fake_urlopen(req, timeout=None):
        llamadas.append(1)
        if len(llamadas) < 3:
            raise urllib.error.URLError("timeout")
        return resp

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    assert mod._post("https://x", {}, {}, 5, stream=True) is resp
    assert len(llamadas) == 3


def test_429_se_reintenta_y_conserva_su_mensaje(monkeypatch, sin_dormir):
    llamadas = []

    def fake_urlopen(req, timeout=None):
        llamadas.append(1)
        raise _http_error(429)

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIError, match="429"):
        mod._post("https://x", {}, {}, 5)
    assert len(llamadas) == mod._RETRY_ATTEMPTS



def test_un_timeout_no_se_reintenta(monkeypatch, sin_dormir):
    # Ya costó la espera entera: repetirla tres veces dejaba casi un minuto sin
    # respuesta en plena clase. Mejor fallar ya y que responda el respaldo.
    llamadas = []

    def fake_urlopen(req, timeout=None):
        llamadas.append(1)
        raise TimeoutError("The read operation timed out")

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(AIError, match="no respondió a tiempo") as info:
        mod._post("https://x", {}, {}, 5)
    assert len(llamadas) == 1
    assert info.value.transient is True


def test_servicio_saturado_es_transitorio_y_legible(monkeypatch, sin_dormir):
    import io

    def busy(req, timeout=None):
        raise urllib.error.HTTPError("https://x", 503, "busy", {},
                                     io.BytesIO(b'{"error":"Service is too busy"}'))

    monkeypatch.setattr(mod.urllib.request, "urlopen", busy)
    with pytest.raises(AIError, match="saturado o caído") as info:
        mod._post("https://x", {}, {}, 5)
    assert info.value.status == 503 and info.value.transient is True


def test_un_error_de_la_peticion_no_es_transitorio(monkeypatch, sin_dormir):
    import io

    def bad_key(req, timeout=None):
        raise urllib.error.HTTPError("https://x", 401, "unauthorized", {}, io.BytesIO(b"bad key"))

    monkeypatch.setattr(mod.urllib.request, "urlopen", bad_key)
    with pytest.raises(AIError) as info:
        mod._post("https://x", {}, {}, 5)
    assert info.value.transient is False
