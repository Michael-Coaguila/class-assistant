"""Tests de la migración de datos a %APPDATA% y del cifrado DPAPI de claves.

Todo corre contra directorios temporales: se monkeypatchean APPDATA/LOCALAPPDATA
y la ubicación legacy, así que nunca se tocan los datos reales del usuario.
"""

import json
import os

import pytest

import class_assistant.settings as mod


@pytest.fixture()
def isolated_dirs(tmp_path, monkeypatch):
    """APPDATA/LOCALAPPDATA y legacy apuntando a carpetas temporales vacías."""
    appdata = tmp_path / "Roaming"
    localappdata = tmp_path / "Local"
    legacy = tmp_path / "proyecto"
    legacy.mkdir()
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("LOCALAPPDATA", str(localappdata))
    monkeypatch.setattr(mod, "_legacy_dir", lambda: str(legacy))
    return appdata / "ClassAssistant", legacy


# ── Rutas ─────────────────────────────────────────────────────────────────────

def test_data_path_usa_appdata(isolated_dirs):
    new_dir, _ = isolated_dirs
    path = mod._data_path("x.json")
    assert path == str(new_dir / "x.json")
    assert os.path.isdir(str(new_dir))  # el directorio se crea solo


def test_log_path_usa_localappdata(isolated_dirs, tmp_path):
    assert mod._log_path() == str(tmp_path / "Local" / "ClassAssistant" / "class_assistant.log")


# ── Migración ─────────────────────────────────────────────────────────────────

def _write_legacy(legacy, name, content):
    (legacy / name).write_text(json.dumps(content), encoding="utf-8")


def test_migra_settings_curso_y_sesiones(isolated_dirs):
    new_dir, legacy = isolated_dirs
    _write_legacy(legacy, mod.Settings.FILENAME, {"llm_provider": "openai"})
    _write_legacy(legacy, mod.Settings.FILENAME + ".bak", {"llm_provider": "openai"})
    _write_legacy(legacy, "class_assistant_course.json", {"folder": "Redes"})
    (legacy / "sessions").mkdir()
    (legacy / "sessions" / "clase1.jsonl").write_text("{}", encoding="utf-8")

    mod.migrate_legacy_data()

    assert (new_dir / mod.Settings.FILENAME).exists()
    assert (new_dir / (mod.Settings.FILENAME + ".bak")).exists()
    assert (new_dir / "class_assistant_course.json").exists()
    assert (new_dir / "sessions" / "clase1.jsonl").exists()
    # Los originales NO se borran (decisión del usuario).
    assert (legacy / mod.Settings.FILENAME).exists()


def test_migracion_idempotente_no_pisa_datos_nuevos(isolated_dirs):
    new_dir, legacy = isolated_dirs
    _write_legacy(legacy, mod.Settings.FILENAME, {"llm_provider": "viejo"})
    new_dir.mkdir(parents=True)
    (new_dir / mod.Settings.FILENAME).write_text(
        json.dumps({"llm_provider": "nuevo"}), encoding="utf-8")

    mod.migrate_legacy_data()

    saved = json.loads((new_dir / mod.Settings.FILENAME).read_text(encoding="utf-8"))
    assert saved["llm_provider"] == "nuevo"


def test_sin_datos_viejos_no_hace_nada(isolated_dirs):
    new_dir, _ = isolated_dirs
    mod.migrate_legacy_data()
    assert not (new_dir / mod.Settings.FILENAME).exists()


# ── Regresión del incidente del 2026-10-13 ───────────────────────────────────
# settings.json desapareció un momento de %APPDATA% (lo movió otro proceso). La app,
# al arrancar, volvió a migrar los datos de julio ENCIMA de los actuales y, con los
# ajustes de entonces (retención por defecto de 90 días), borró 30 clases.

def _legacy_completo(legacy):
    _write_legacy(legacy, mod.Settings.FILENAME, {"course_folder": "curso de julio"})
    _write_legacy(legacy, mod.Settings.FILENAME + ".bak", {"course_folder": "curso de julio"})
    _write_legacy(legacy, "class_assistant_course.json", {"docs": ["material de julio"]})
    (legacy / "sessions").mkdir()
    (legacy / "sessions" / "julio.jsonl").write_text("{}", encoding="utf-8")


@pytest.mark.parametrize("superviviente", [
    mod.Settings.FILENAME + ".bak", "class_assistant_course.json", "sessions"])
def test_no_se_vuelve_a_migrar_si_queda_cualquier_dato_del_usuario(isolated_dirs, superviviente):
    new_dir, legacy = isolated_dirs
    _legacy_completo(legacy)
    new_dir.mkdir(parents=True)
    if superviviente == "sessions":
        (new_dir / "sessions").mkdir()
    else:
        (new_dir / superviviente).write_text(json.dumps({"mio": True}), encoding="utf-8")

    mod.migrate_legacy_data()        # settings.json falta, pero la carpeta NO está vacía

    assert not (new_dir / mod.Settings.FILENAME).exists()      # no se restauró julio
    assert not (new_dir / "sessions" / "julio.jsonl").exists()
    if superviviente != "sessions":
        assert json.loads((new_dir / superviviente).read_text(encoding="utf-8")) == {"mio": True}


def test_ajustes_perdidos_se_recuperan_del_respaldo_propio_no_de_julio(isolated_dirs):
    new_dir, legacy = isolated_dirs
    _legacy_completo(legacy)
    new_dir.mkdir(parents=True)
    (new_dir / (mod.Settings.FILENAME + ".bak")).write_text(
        json.dumps({"course_folder": "mi curso de hoy"}), encoding="utf-8")
    mod.migrate_legacy_data()
    s = mod.Settings()
    assert s.get("course_folder") == "mi curso de hoy"
    assert s.loaded_from_file is False            # vino del respaldo: no es de fiar para borrar


def test_guardar_nunca_deja_la_carpeta_sin_settings(isolated_dirs, monkeypatch):
    s = mod.Settings()
    s.set("course_topic", "uno")
    real_replace = mod.os.replace
    vistos = []

    def replace_vigilado(src, dst):
        vistos.append(os.path.exists(s._path))    # ¿existe el principal en ESTE instante?
        return real_replace(src, dst)

    monkeypatch.setattr(mod.os, "replace", replace_vigilado)
    s.set("course_topic", "dos")
    assert vistos and all(vistos)
    assert mod.Settings().get("course_topic") == "dos"


def test_guardar_conserva_la_version_anterior_como_respaldo(isolated_dirs):
    s = mod.Settings()
    s.set("course_topic", "uno")
    s.set("course_topic", "dos")
    bak = json.loads(open(s._path + ".bak", encoding="utf-8").read())
    assert bak["course_topic"] == "uno"
    assert not os.path.exists(s._path + ".bak.tmp") and not os.path.exists(s._path + ".tmp")


def test_origen_de_los_ajustes(isolated_dirs):
    new_dir, _ = isolated_dirs
    assert mod.Settings().loaded_from_file is False          # primer arranque: por defecto
    assert mod.Settings().loaded_from_file is True           # ya existe su archivo
    os.remove(str(new_dir / mod.Settings.FILENAME))
    (new_dir / (mod.Settings.FILENAME + ".bak")).write_text(
        json.dumps({"session_retention_days": 90}), encoding="utf-8")
    s = mod.Settings()                                       # carga el respaldo y lo rematerializa
    assert s.get("session_retention_days") == 90
    assert s.loaded_from_file is False                       # …pero sigue sin ser de fiar


def test_por_defecto_no_se_borra_ninguna_clase(isolated_dirs):
    assert mod.Settings().get("session_retention_days") == 0


# ── Cifrado DPAPI de claves API ──────────────────────────────────────────────

def test_claves_api_se_cifran_en_disco(isolated_dirs):
    s = mod.Settings()
    s.set("llm_api_key", "sk-secreta-123")

    raw = json.loads(open(s._path, encoding="utf-8").read())
    assert raw["llm_api_key"].startswith(mod._DPAPI_PREFIX)
    assert "sk-secreta-123" not in raw["llm_api_key"]
    # En memoria y al recargar, la clave vuelve en claro.
    assert s.get("llm_api_key") == "sk-secreta-123"
    assert mod.Settings().get("llm_api_key") == "sk-secreta-123"


def test_settings_viejos_en_claro_siguen_cargando(isolated_dirs):
    new_dir, _ = isolated_dirs
    new_dir.mkdir(parents=True, exist_ok=True)
    (new_dir / mod.Settings.FILENAME).write_text(
        json.dumps({"llm_api_key": "clave-en-claro"}), encoding="utf-8")
    assert mod.Settings().get("llm_api_key") == "clave-en-claro"


def test_blob_dpapi_corrupto_degrada_a_vacio(isolated_dirs):
    new_dir, _ = isolated_dirs
    new_dir.mkdir(parents=True, exist_ok=True)
    (new_dir / mod.Settings.FILENAME).write_text(
        json.dumps({"llm_api_key": mod._DPAPI_PREFIX + "bm8tZXMtdW4tYmxvYg=="}),
        encoding="utf-8")
    # No crashea: la clave se descarta, queda registrada como "ilegible" y la
    # UI la pedirá de nuevo.
    s = mod.Settings()
    assert s.get("llm_api_key") == ""
    assert s.secret_errors().get("llm_api_key") == "ilegible"


def test_error_ilegible_persiste_hasta_reintroducir_la_clave(isolated_dirs):
    new_dir, _ = isolated_dirs
    new_dir.mkdir(parents=True, exist_ok=True)
    (new_dir / mod.Settings.FILENAME).write_text(
        json.dumps({"llm_api_key": mod._DPAPI_PREFIX + "bm8tZXMtdW4tYmxvYg=="}),
        encoding="utf-8")
    s = mod.Settings()
    s.set("course_topic", "X")  # un save cualquiera no borra el aviso
    assert s.secret_errors().get("llm_api_key") == "ilegible"
    s.set("llm_api_key", "sk-nueva")  # reintroducir la clave sí lo resuelve
    assert "llm_api_key" not in s.secret_errors()


class _Win32cryptRoto:
    """Stub de win32crypt cuyo cifrado siempre falla."""

    @staticmethod
    def CryptProtectData(*args, **kwargs):
        raise OSError("DPAPI no disponible")


def test_clave_no_se_guarda_en_claro_si_dpapi_falla(isolated_dirs, monkeypatch):
    import sys
    s = mod.Settings()
    monkeypatch.setitem(sys.modules, "win32crypt", _Win32cryptRoto())
    s.set("llm_api_key", "sk-secreta-123")

    raw = json.loads(open(s._path, encoding="utf-8").read())
    assert "llm_api_key" not in raw                    # ni cifrada NI en claro
    assert s.get("llm_api_key") == "sk-secreta-123"    # en memoria sigue viva
    assert s.secret_errors().get("llm_api_key") == "no_cifrada"


def test_campos_no_secretos_quedan_en_claro(isolated_dirs):
    s = mod.Settings()
    s.set("course_topic", "Subnetting")
    raw = json.loads(open(s._path, encoding="utf-8").read())
    assert raw["course_topic"] == "Subnetting"
