"""Tests de las pantallas de Contexto y Configuración: lo que el usuario elige en
ellas y lo que se guarda. Los datos se aíslan en un %APPDATA% temporal.
"""

import json
import os

import pytest
from PyQt5.QtWidgets import QPushButton, QSpinBox

from class_assistant.course_context import CourseContext
from class_assistant.settings import Settings
from class_assistant.ui.dialogs import CourseDialog
from class_assistant.ui.settings_dialog import SettingsDialog


@pytest.fixture()
def ajustes(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    # Tres clases guardadas en dos cursos: de ahí sale el desplegable.
    for course, name in (("Redes", "a"), ("Arquitectura de Software", "b"), ("Redes", "c")):
        folder = tmp_path / "ClassAssistant" / "sessions" / course.replace(" ", "-")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.jsonl").write_text(
            json.dumps({"type": "meta", "started": "2026-10-01T10:00:00", "topic": name,
                        "course": course}) + "\n", encoding="utf-8")
    return Settings()


def _contexto(qtbot, ajustes):
    dlg = CourseDialog(None, ajustes, CourseContext(ajustes), None)
    qtbot.addWidget(dlg)
    return dlg


# ── Contexto de la clase ──────────────────────────────────────────────────────

def test_el_curso_es_un_desplegable_con_las_carpetas_existentes(qtbot, ajustes):
    ajustes.set("course_folder", "Redes")
    dlg = _contexto(qtbot, ajustes)
    combo = dlg._course_input
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "Arquitectura de Software", "Redes"]           # sin repetir y ordenadas
    assert combo.currentText() == "Redes"


def test_se_puede_escribir_un_curso_nuevo(qtbot, ajustes):
    dlg = _contexto(qtbot, ajustes)
    dlg._course_input.setCurrentText("  Base de Datos II ")
    dlg._on_save()
    assert ajustes.get("course_folder") == "Base de Datos II"


def test_elegir_un_curso_existente_lo_guarda(qtbot, ajustes):
    dlg = _contexto(qtbot, ajustes)
    dlg._course_input.setCurrentIndex(dlg._course_input.findText("Arquitectura de Software"))
    dlg._on_save()
    assert ajustes.get("course_folder") == "Arquitectura de Software"


def test_un_curso_que_aun_no_tiene_clases_se_conserva(qtbot, ajustes):
    ajustes.set("course_folder", "Curso recién creado")
    dlg = _contexto(qtbot, ajustes)
    assert dlg._course_input.currentText() == "Curso recién creado"


def test_curso_y_tema_tienen_boton_de_borrado_rapido(qtbot, ajustes):
    ajustes.set("course_topic", "Subnetting y VLSM")
    dlg = _contexto(qtbot, ajustes)
    assert dlg._topic.isClearButtonEnabled()
    assert dlg._course_input.lineEdit().isClearButtonEnabled()
    dlg._topic.clear()                                  # lo que hace la ✕
    dlg._topic.setText("Enrutamiento OSPF")
    dlg._on_save()
    assert ajustes.get("course_topic") == "Enrutamiento OSPF"


def test_los_botones_de_las_zonas_con_scroll_conservan_su_fondo(qtbot, ajustes):
    # Una hoja de estilo sin selector en el contenedor se heredaba a todos los hijos y
    # dejaba «Agregar archivo» y «+» sin fondo, como texto suelto.
    dlg = _contexto(qtbot, ajustes)
    for widget in dlg.findChildren(QPushButton) + [dlg._add_btn.parentWidget()]:
        own = widget.styleSheet().replace(" ", "")
        assert not own.startswith("background:transparent")
    assert "#scrollContent" in dlg._add_btn.parentWidget().styleSheet()


# ── Configuración ─────────────────────────────────────────────────────────────

def _config(qtbot, ajustes):
    dlg = SettingsDialog(None, ajustes, [(20, "Altavoces")], [(24, "Micrófono")], None)
    qtbot.addWidget(dlg)
    return dlg


def test_el_filtro_de_eco_del_microfono_se_puede_apagar(qtbot, ajustes):
    dlg = _config(qtbot, ajustes)
    assert dlg._mic_echo.isChecked() is True            # activado por defecto
    dlg._mic_echo.setChecked(False)                     # «uso auriculares»
    dlg._on_save()
    assert Settings().get("mic_echo_suppression") is False


def test_los_campos_numericos_llevan_el_tema_oscuro(qtbot, ajustes):
    dlg = _config(qtbot, ajustes)
    hoja = dlg.styleSheet()
    assert "QSpinBox {" in hoja and "QSpinBox::up-arrow" in hoja
    assert dlg.findChildren(QSpinBox)                   # hay campos a los que aplica
    # Las flechas son imágenes generadas: tienen que existir.
    ruta = hoja.split("QSpinBox::up-arrow { image: url(")[1].split(")")[0]
    assert os.path.exists(ruta)


def test_guardar_la_configuracion_no_cambia_lo_que_no_se_toco(qtbot, ajustes):
    ajustes.set("stt_model", "auto")
    ajustes.set("session_retention_days", 0)
    dlg = _config(qtbot, ajustes)
    dlg._on_save()
    again = Settings()
    assert again.get("stt_model") == "auto"
    assert again.get("session_retention_days") == 0     # sigue en «conservar todo»
