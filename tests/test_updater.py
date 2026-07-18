"""Tests del updater (class_assistant/updater.py), sin red.

Se simula una "instalación" en tmp_path (runtime/RUNTIME_VERSION + app/<v>/) y
una "release" servida por file:// con el formato de la API de GitHub.
"""

import hashlib
import json
import zipfile

import pytest

import class_assistant.updater as up

# ── Utilidades puras ──────────────────────────────────────────────────────────

def test_parse_semver():
    assert up.parse_semver("1.2.3") == (1, 2, 3)
    assert up.parse_semver("v1.2.3") == (1, 2, 3)
    assert up.parse_semver("v1.2") is None
    assert up.parse_semver("basura") is None
    assert up.parse_semver("") is None
    assert up.parse_semver("v1.10.0") > up.parse_semver("v1.9.9")


# ── Entorno simulado ──────────────────────────────────────────────────────────

class FakeSettings:
    def __init__(self, **over):
        self._d = {"update_check_enabled": True, "update_repo": "u/r",
                   "update_last_check": 0}
        self._d.update(over)

    def get(self, k, default=None):
        return self._d.get(k, default)

    def set(self, k, v):
        self._d[k] = v


@pytest.fixture()
def fake_install(tmp_path, monkeypatch):
    """Instalación simulada: root/runtime/RUNTIME_VERSION + root/app/0.9.0/class_assistant."""
    root = tmp_path / "install"
    (root / "runtime").mkdir(parents=True)
    (root / "runtime" / "RUNTIME_VERSION").write_text("rt-aaa\n", encoding="ascii")
    pkg = root / "app" / "0.9.0" / "class_assistant"
    pkg.mkdir(parents=True)
    (root / "app" / "0.9.0" / ".complete").write_text("ok", encoding="ascii")
    monkeypatch.setattr(up, "install_root", lambda: str(root))
    monkeypatch.setattr(up, "_updates_dir", lambda: str(tmp_path / "updates"))
    # Los tests sirven las releases por file://, que en producción está vetado.
    monkeypatch.setenv("CLASS_ASSISTANT_DEV_UPDATES", "1")
    return root


def _make_release(tmp_path, version, runtime_version="rt-aaa", zip_content=b"data",
                  extra_zip_members=None, sign_key=None):
    """Crea app zip + manifest (+ firma opcional) + release JSON servidos por file://."""
    zip_path = tmp_path / f"app-{version}.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("class_assistant/__init__.py", zip_content)
        for name, data in (extra_zip_members or {}).items():
            zf.writestr(name, data)
    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()

    manifest = {"version": version, "runtime_version": runtime_version,
                "app_zip": f"app-{version}.zip", "app_zip_sha256": sha,
                "installer": f"Setup-{version}.exe", "installer_sha256": "00"}
    man_path = tmp_path / "manifest.json"
    man_path.write_text(json.dumps(manifest), encoding="utf-8")

    assets = [
        {"name": "manifest.json", "browser_download_url": man_path.as_uri()},
        {"name": f"app-{version}.zip", "browser_download_url": zip_path.as_uri()},
    ]
    if sign_key is not None:
        import base64
        sig_path = tmp_path / "manifest.json.sig"
        sig_path.write_bytes(base64.b64encode(sign_key.sign(man_path.read_bytes()).signature))
        assets.append({"name": "manifest.json.sig", "browser_download_url": sig_path.as_uri()})
    release = {"tag_name": f"v{version}", "assets": assets}
    rel_path = tmp_path / "latest.json"
    rel_path.write_text(json.dumps(release), encoding="utf-8")
    return rel_path.as_uri()


# ── check_for_update ──────────────────────────────────────────────────────────

def test_check_devuelve_update_de_app(fake_install, tmp_path, monkeypatch):
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", _make_release(tmp_path, "99.0.0"))
    s = FakeSettings()
    info = up.check_for_update(s)
    assert info["version"] == "99.0.0"
    assert info["runtime_changed"] is False
    assert info["app_zip_url"]
    assert s.get("update_last_check") > 0  # el throttle quedó registrado


def test_check_detecta_cambio_de_runtime(fake_install, tmp_path, monkeypatch):
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL",
                       _make_release(tmp_path, "99.0.0", runtime_version="rt-bbb"))
    info = up.check_for_update(FakeSettings())
    assert info["runtime_changed"] is True


def test_check_ignora_versiones_no_mas_nuevas(fake_install, tmp_path, monkeypatch):
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", _make_release(tmp_path, "0.0.1"))
    assert up.check_for_update(FakeSettings()) is None


def test_check_respeta_throttle_24h(fake_install, tmp_path, monkeypatch):
    import time
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", _make_release(tmp_path, "99.0.0"))
    s = FakeSettings(update_last_check=time.time())
    assert up.check_for_update(s) is None
    assert up.check_for_update(s, force=True) is not None


def test_check_desactivado_por_setting(fake_install, tmp_path, monkeypatch):
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", _make_release(tmp_path, "99.0.0"))
    assert up.check_for_update(FakeSettings(update_check_enabled=False)) is None


def test_check_en_desarrollo_se_desactiva(tmp_path, monkeypatch):
    monkeypatch.setattr(up, "install_root", lambda: None)
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", _make_release(tmp_path, "99.0.0"))
    assert up.check_for_update(FakeSettings()) is None


def test_check_error_de_red_es_silencioso(fake_install, monkeypatch):
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", "file:///no/existe.json")
    assert up.check_for_update(FakeSettings()) is None  # no lanza


# ── Restricción de esquema del override (solo https sin el flag DEV) ─────────

_GITHUB_URL = "https://api.github.com/repos/u/r/releases/latest"


def test_override_no_https_se_ignora_sin_flag_dev(monkeypatch):
    monkeypatch.delenv("CLASS_ASSISTANT_DEV_UPDATES", raising=False)
    for insegura in ("file:///c/evil.json", "http://evil/latest.json"):
        monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", insegura)
        # Cae al repo configurado (origen legítimo), no a la URL insegura.
        assert up._latest_release_url(FakeSettings()) == _GITHUB_URL


def test_override_https_se_acepta_sin_flag_dev(monkeypatch):
    monkeypatch.delenv("CLASS_ASSISTANT_DEV_UPDATES", raising=False)
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", "https://miservidor/latest.json")
    assert up._latest_release_url(FakeSettings()) == "https://miservidor/latest.json"


def test_override_file_requiere_flag_dev(monkeypatch):
    monkeypatch.setenv("CLASS_ASSISTANT_DEV_UPDATES", "1")
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", "file:///c/pruebas.json")
    assert up._latest_release_url(FakeSettings()) == "file:///c/pruebas.json"


# ── Firma ed25519 del manifest ────────────────────────────────────────────────

def _keypair():
    from nacl.signing import SigningKey
    sk = SigningKey.generate()
    return sk, bytes(sk.verify_key).hex()


def test_check_exige_firma_cuando_hay_clave_publica(fake_install, tmp_path, monkeypatch):
    _sk, pub = _keypair()
    monkeypatch.setattr(up, "_MANIFEST_PUBKEY_HEX", pub)
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", _make_release(tmp_path, "99.0.0"))
    assert up.check_for_update(FakeSettings()) is None  # release sin .sig → se ignora


def test_check_acepta_firma_valida(fake_install, tmp_path, monkeypatch):
    sk, pub = _keypair()
    monkeypatch.setattr(up, "_MANIFEST_PUBKEY_HEX", pub)
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL",
                       _make_release(tmp_path, "99.0.0", sign_key=sk))
    info = up.check_for_update(FakeSettings())
    assert info["version"] == "99.0.0"


def test_check_rechaza_firma_de_otra_clave(fake_install, tmp_path, monkeypatch):
    _sk, pub = _keypair()
    otra_clave, _ = _keypair()
    monkeypatch.setattr(up, "_MANIFEST_PUBKEY_HEX", pub)
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL",
                       _make_release(tmp_path, "99.0.0", sign_key=otra_clave))
    assert up.check_for_update(FakeSettings()) is None


def test_sin_clave_publica_no_exige_firma(fake_install, tmp_path, monkeypatch):
    monkeypatch.setattr(up, "_MANIFEST_PUBKEY_HEX", "")
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", _make_release(tmp_path, "99.0.0"))
    assert up.check_for_update(FakeSettings())["version"] == "99.0.0"


# ── stage_app_update ──────────────────────────────────────────────────────────

def test_stage_extrae_y_marca_complete(fake_install, tmp_path, monkeypatch):
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", _make_release(tmp_path, "99.0.0"))
    info = up.check_for_update(FakeSettings())
    assert up.stage_app_update(info) is True
    target = fake_install / "app" / "99.0.0"
    assert (target / ".complete").exists()
    assert (target / "class_assistant" / "__init__.py").exists()
    # No tocó la versión en ejecución.
    assert (fake_install / "app" / "0.9.0" / ".complete").exists()


def test_stage_rechaza_sha_incorrecto(fake_install, tmp_path, monkeypatch):
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", _make_release(tmp_path, "99.0.0"))
    info = up.check_for_update(FakeSettings())
    info["app_zip_sha256"] = "0" * 64
    assert up.stage_app_update(info) is False
    assert not (fake_install / "app" / "99.0.0" / ".complete").exists()


def test_stage_rechaza_zip_slip(fake_install, tmp_path, monkeypatch):
    # Miembro "../evil.txt": escaparía de app/99.0.0/ hacia app/. El zip entero
    # se rechaza y no queda nada extraído fuera del destino.
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL",
                       _make_release(tmp_path, "99.0.0",
                                     extra_zip_members={"../evil.txt": b"pwned"}))
    info = up.check_for_update(FakeSettings())
    assert up.stage_app_update(info) is False
    assert not (fake_install / "app" / "evil.txt").exists()
    assert not (fake_install / "app" / "99.0.0" / ".complete").exists()


def test_stage_idempotente(fake_install, tmp_path, monkeypatch):
    monkeypatch.setenv("CLASS_ASSISTANT_UPDATE_URL", _make_release(tmp_path, "99.0.0"))
    info = up.check_for_update(FakeSettings())
    assert up.stage_app_update(info) is True
    assert up.stage_app_update(info) is True  # segunda vez: ya está, no falla
