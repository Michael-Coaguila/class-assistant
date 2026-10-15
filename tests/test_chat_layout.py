"""Tests del ajuste del chat al redimensionar la ventana (ChatPanel + _WrapLabel).

Miden geometría real, así que necesitan una fuente: en los runners de CI Qt
offscreen no tiene ninguna (todo el texto mide 0) y los tests se saltan.
"""

import pytest
from PyQt5.QtGui import QFontMetrics
from PyQt5.QtWidgets import QApplication

from class_assistant.ui.panels.chat_panel import ChatPanel
from class_assistant.ui.widgets import _WrapLabel

_LARGO = ("La gestión de incidentes busca restaurar el servicio lo antes posible, mientras "
          "que la gestión de problemas investiga la causa raíz para que no vuelva a "
          "ocurrir. Por ejemplo: si el correo se cae, restaurarlo es el incidente y "
          "averiguar por qué se cayó es el problema.")


@pytest.fixture()
def chat(qtbot):
    if QFontMetrics(QApplication.font()).horizontalAdvance("texto de prueba") <= 0:
        pytest.skip("Qt sin fuentes (CI offscreen): no se puede medir texto")
    panel = ChatPanel({"course_topic": ""})
    qtbot.addWidget(panel)
    panel.resize(320, 500)
    panel.show()
    return panel


def _asentar(panel, width):
    panel.resize(width, 500)
    for _ in range(6):
        QApplication.processEvents()


def _texto(widget):
    return widget.findChildren(_WrapLabel)[-1]


def test_la_caja_encoge_al_ensanchar_la_ventana(chat):
    # QLabel.heightForWidth() nunca baja del mínimo vigente: la altura solo crecía y,
    # al ensanchar tras haber estrechado, la caja se quedaba alta con un hueco debajo.
    chat.show_proactive(_LARGO)
    card = chat._chat_v.itemAt(0).widget()
    _asentar(chat, 260)
    estrecha = _texto(card).height()
    _asentar(chat, 800)
    ancha = _texto(card).height()
    assert ancha < estrecha
    _asentar(chat, 260)
    assert _texto(card).height() == estrecha          # y vuelve a crecer al estrechar


def test_el_texto_nunca_queda_cortado(chat):
    chat.add_user_question(_LARGO)
    chat.answer_start()
    chat.answer_append(_LARGO)
    chat.answer_finish(_LARGO)
    chat.show_catchup(_LARGO)
    for width in (260, 420, 900, 300):
        _asentar(chat, width)
        for i in range(chat._chat_v.count()):
            label = _texto(chat._chat_v.itemAt(i).widget())
            assert label.height() >= label.heightForWidth(label.width()), (width, i)


def test_las_burbujas_siguen_el_ancho_del_chat(chat):
    # Antes tenían un tope fijo de 300 px: con la ventana ancha se quedaban estrechas.
    chat.answer_start()
    chat.answer_append(_LARGO)
    chat.answer_finish(_LARGO)
    bubble = chat._bubbles[-1]
    _asentar(chat, 900)
    ancho = chat.viewport().width()
    assert 0.6 * ancho < bubble.width() <= ancho      # aprovecha el sitio, sin salirse
    _asentar(chat, 280)
    assert bubble.width() <= chat.viewport().width()


def test_una_respuesta_corta_da_una_burbuja_pequena(chat):
    chat.answer_start()
    chat.answer_append("Sí.")
    chat.answer_finish("Sí.")
    _asentar(chat, 900)
    assert chat._bubbles[-1].width() < 0.4 * chat.viewport().width()


# ── La explicación de una captura se va escribiendo en su tarjeta ─────────────

def test_la_captura_se_rellena_en_streaming_en_una_sola_tarjeta(chat):
    chat.show_slide_loading()
    antes = chat._chat_v.count()
    chat.slide_stream_append("La correcta ")
    chat.slide_stream_append("es **b)**.")
    assert chat._slide_loading is None                 # la tarjeta de carga ya no está
    assert chat._chat_v.count() == antes               # se sustituyó por la definitiva
    card = chat._chat_v.itemAt(chat._chat_v.count() - 1).widget()
    assert _texto(card).text() == "La correcta es **b)**."     # crudo mientras llega
    chat.show_slide_explanation("La correcta es **b)**.")
    assert chat._chat_v.count() == antes               # misma tarjeta, no una segunda
    assert "<b>" in _texto(card).text() or "font-weight" in _texto(card).text()
    assert chat._slide_stream is None


def test_la_captura_sin_streaming_sigue_mostrandose(chat):
    chat.show_slide_explanation("Explicación completa.")
    card = chat._chat_v.itemAt(chat._chat_v.count() - 1).widget()
    assert "Explicación completa." in _texto(card).text()
