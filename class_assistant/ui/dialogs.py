"""Diálogos de la app: base oscura, curso, sesiones y resumen."""

import logging
import os
from datetime import datetime

from PyQt5.QtCore import QObject, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPainterPath
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from class_assistant import session_store
from class_assistant.text_format import md_to_html as _md_to_html
from class_assistant.ui.icons import icon, spin
from class_assistant.ui.theme import (
    _CHAT_STYLE,
    _SCROLLBAR,
    _SETTINGS_STYLE,
    spin_arrow_style,
)
from class_assistant.ui.widgets import (
    FlowLayout,
    _Chip,
    _ElideLabel,
    _enable_kinetic_scroll,
)

_log = logging.getLogger(__name__)

# Iconos por extensión para la lista de documentos del curso.
_FILE_ICONS = {".pdf": "fa5s.file-pdf", ".docx": "fa5s.file-word", ".doc": "fa5s.file-word",
               ".pptx": "fa5s.file-powerpoint", ".ppt": "fa5s.file-powerpoint",
               ".xlsx": "fa5s.file-excel", ".xlsm": "fa5s.file-excel",
               ".xls": "fa5s.file-excel", ".csv": "fa5s.file-csv",
               ".txt": "fa5s.file-alt", ".md": "fa5s.file-alt"}
_DOC_FILTER = ("Documentos (*.pdf *.docx *.doc *.pptx *.ppt *.xlsx *.xlsm *.xls *.csv "
               "*.txt *.md *.png *.jpg *.jpeg);;Todos (*.*)")


class _AddDocsWorker(QObject):
    """Adjunta documentos fuera del hilo de la GUI: convertir un .ppt con Office o
    leer por OCR un PDF escaneado de 60 páginas tarda, y la ventana no debe
    congelarse. Solo emite; el diálogo actualiza sus widgets en sus slots."""
    progress = pyqtSignal(str)
    finished = pyqtSignal(list)   # ["archivo: motivo", …] de los que NO se pudieron añadir

    def __init__(self, course, paths):
        super().__init__()
        self._course = course
        self._paths = paths

    def run(self):
        failed = []
        for path in self._paths:
            name = os.path.basename(path)
            self.progress.emit(f"Leyendo {name}…")
            try:
                self._course.add_document(
                    path, progress=lambda msg, n=name: self.progress.emit(f"{n}: {msg}"))
            except Exception as e:  # noqa: BLE001
                failed.append(f"{name}: {e}")
        self.finished.emit(failed)


class _DarkDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setStyleSheet(_SETTINGS_STYLE + spin_arrow_style())
        self._drag = None

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(0, 0, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(float(rect.x()), float(rect.y()),
                            float(rect.width()), float(rect.height()), 14.0, 14.0)
        p.fillPath(path, QColor(27, 29, 39))
        p.setPen(QColor(42, 46, 58))
        p.drawPath(path)
        p.end()

    def _header(self, title, icon_name=None):
        head = QWidget()
        hl = QHBoxLayout(head)
        hl.setContentsMargins(16, 12, 10, 6)
        hl.setSpacing(8)
        if icon_name:
            ic = QLabel()
            ic.setPixmap(icon(icon_name, "#9ad29a").pixmap(18, 18))
            hl.addWidget(ic)
        t = QLabel(title)
        t.setObjectName("section")
        hl.addWidget(t)
        hl.addStretch(1)
        x = QPushButton()
        x.setIcon(icon("fa5s.times", "#9aa3b0"))
        x.setIconSize(QSize(13, 13))
        x.setFixedSize(26, 26)
        x.setFocusPolicy(Qt.NoFocus)
        x.setStyleSheet("QPushButton { background: transparent; border: none; }"
                        " QPushButton:hover { background: #3a3f4d; border-radius: 7px; }")
        x.clicked.connect(self.reject)
        hl.addWidget(x)
        return head

    def _wrap_scroll(self, content):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        # Sin scroll horizontal: el contenido se ciñe al ancho del panel (evita que un
        # widget de ancho mínimo grande —p.ej. un nombre de archivo largo— desplace todo
        # hacia la derecha y se salga del borde).
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Con selector: una hoja de estilo SIN selector se hereda a todos los hijos, y
        # dejaba sin fondo a los botones de dentro (parecían texto suelto).
        content.setObjectName("scrollContent")
        content.setStyleSheet("#scrollContent { background: transparent; }")
        scroll.setWidget(content)
        scroll.viewport().setObjectName("scrollViewport")
        scroll.viewport().setStyleSheet("#scrollViewport { background: transparent; }")
        return scroll

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.pos().y() < 48:
            self._drag = e.globalPos() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() == Qt.LeftButton:
            self.move(e.globalPos() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None


# ── Ventana de Configuración: dispositivos · STT (local/nube) · LLM ─────────────

class CourseDialog(_DarkDialog):
    """Pantalla propia para el material del curso (separada de Configuración)."""

    def __init__(self, parent, settings, course, term_generator=None):
        super().__init__(parent)
        self._settings = settings
        self._course = course
        # Runner asíncrono fn(topic, existing, on_done, on_error) que pide términos al LLM
        # (lo provee el controlador). None = autogeneración no disponible.
        self._term_generator = term_generator
        self._closed = False   # una generación tardía no debe tocar un diálogo ya cerrado
        self._adding = None    # (hilo, worker) mientras se adjuntan documentos
        self._terms = [t.strip() for t in (settings.get("course_terms", "") or "").split(",")
                       if t.strip()]
        self.setMinimumWidth(430)
        self.resize(460, 600)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._header("Contexto de la clase", "fa5s.book"))

        content = QWidget()
        v = QVBoxLayout(content)
        v.setContentsMargins(16, 6, 16, 14)
        v.setSpacing(8)

        v.addWidget(self._cap("Curso · agrupa las clases en una carpeta (y en Obsidian)"))
        # Desplegable con las carpetas de curso que ya existen (elegir una evita crear
        # variantes por una tilde o una mayúscula) y editable para escribir una nueva.
        self._course_input = QComboBox()
        self._course_input.setEditable(True)
        self._course_input.setInsertPolicy(QComboBox.NoInsert)
        self._course_input.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._course_input.setMinimumContentsLength(10)
        self._course_input.addItems(
            sorted({s["course"] for s in session_store.list_sessions() if s["course"]},
                   key=str.casefold))
        self._course_input.setCurrentText(settings.get("course_folder", "") or "")
        self._course_input.lineEdit().setPlaceholderText(
            "Elige un curso o escribe uno nuevo")
        self._course_input.lineEdit().setClearButtonEnabled(True)   # ✕ para vaciarlo
        self._course_input.completer().setCaseSensitivity(Qt.CaseInsensitive)
        v.addWidget(self._course_input)

        v.addWidget(self._cap("Tema de la clase · mejora transcripción y respuestas"))
        self._topic = QLineEdit(settings.get("course_topic", "") or "")
        self._topic.setPlaceholderText("Ej. Subnetting y VLSM")
        self._topic.setClearButtonEnabled(True)   # ✕: cambiar de tema sin seleccionarlo
        v.addWidget(self._topic)

        thead = QHBoxLayout()
        thead.setContentsMargins(0, 0, 0, 0)
        thead.addWidget(self._cap("Términos técnicos · afinan la transcripción"), 1)
        self._clear_terms_btn = QPushButton("  Limpiar")
        self._clear_terms_btn.setIcon(icon("fa5s.trash-alt", "#9aa3b0"))
        self._clear_terms_btn.setIconSize(QSize(11, 11))
        self._clear_terms_btn.setCursor(Qt.PointingHandCursor)
        self._clear_terms_btn.setFocusPolicy(Qt.NoFocus)
        self._clear_terms_btn.setToolTip("Quitar todos los términos")
        self._clear_terms_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #9aa3b0; border: none;"
            " font-size: 11px; padding: 2px 6px; } QPushButton:hover { color: #ff8a80; }")
        self._clear_terms_btn.clicked.connect(self._clear_terms)
        thead.addWidget(self._clear_terms_btn)
        v.addLayout(thead)

        self._chips_box = QWidget()
        self._chips_box.setObjectName("chipsbox")
        self._chips_box.setStyleSheet(
            "QWidget#chipsbox { background: rgba(255,255,255,0.025);"
            " border: 1px solid #2a2e3a; border-radius: 8px; }")
        self._chips_box.setMinimumHeight(38)
        sp = self._chips_box.sizePolicy()
        sp.setHeightForWidth(True)
        self._chips_box.setSizePolicy(sp)
        self._chips_flow = FlowLayout(self._chips_box, spacing=6)
        self._chips_flow.setContentsMargins(8, 8, 8, 8)
        v.addWidget(self._chips_box)
        addrow = QHBoxLayout()
        self._term_input = QLineEdit()
        self._term_input.setPlaceholderText("escribe un término y pulsa Enter…")
        self._term_input.returnPressed.connect(self._add_term)
        addrow.addWidget(self._term_input, 1)
        addbtn = QPushButton()
        addbtn.setIcon(icon("fa5s.plus", "#e6e6e6"))
        addbtn.setIconSize(QSize(12, 12))
        addbtn.setFixedWidth(40)
        addbtn.setToolTip("Añadir el término")
        addbtn.setFocusPolicy(Qt.NoFocus)
        addbtn.clicked.connect(self._add_term)
        addrow.addWidget(addbtn)
        v.addLayout(addrow)

        # Autogeneración con IA: a partir del tema de arriba, el LLM propone el vocabulario.
        self._gen_btn = QPushButton("  Generar términos con IA")
        self._gen_btn.setIcon(icon("fa5s.magic", "#ffffff"))
        self._gen_btn.setIconSize(QSize(14, 14))
        self._gen_btn.setCursor(Qt.PointingHandCursor)
        self._gen_btn.setFocusPolicy(Qt.NoFocus)
        self._gen_btn.setToolTip("Propone términos técnicos a partir del tema/curso de arriba")
        self._gen_btn.setStyleSheet(
            "QPushButton { background: #6C5CE7; color: white; border: none; border-radius: 8px;"
            " padding: 9px 12px; font-size: 12px; font-weight: 600; text-align: left; }"
            " QPushButton:hover { background: #7d6ef0; }"
            " QPushButton:disabled { background: #3a3550; color: #b6aee0; }")
        self._gen_btn.clicked.connect(self._on_generate)
        v.addWidget(self._gen_btn)
        self._gen_status = QLabel("")
        self._gen_status.setObjectName("cap")
        self._gen_status.setWordWrap(True)
        self._gen_status.setVisible(False)
        v.addWidget(self._gen_status)
        self._rebuild_chips()

        v.addWidget(self._cap("Material del curso (sílabo, diapositivas, tu exposición…)"))
        self._docs_box = QWidget()
        self._docs_v = QVBoxLayout(self._docs_box)
        self._docs_v.setContentsMargins(0, 0, 0, 0)
        self._docs_v.setSpacing(6)
        v.addWidget(self._docs_box)
        self._add_btn = QPushButton("  Agregar archivo (PDF, Word, PowerPoint, Excel, texto)")
        self._add_btn.setIcon(icon("fa5s.upload", "#e6e6e6"))
        self._add_btn.setIconSize(QSize(13, 13))
        self._add_btn.setFocusPolicy(Qt.NoFocus)
        self._add_btn.clicked.connect(self._add_documents)
        v.addWidget(self._add_btn)
        self._docs_status = QLabel("")
        self._docs_status.setObjectName("cap")
        self._docs_status.setWordWrap(True)
        self._docs_status.setStyleSheet("color: #ff8a80;")
        self._docs_status.setVisible(False)
        v.addWidget(self._docs_status)
        self._docs_priority = QCheckBox("Priorizar estos documentos al responder")
        self._docs_priority.setStyleSheet("QCheckBox { color: #cdd6e0; font-size: 12px; }")
        self._docs_priority.setFocusPolicy(Qt.NoFocus)
        self._docs_priority.setChecked(bool(settings.get("docs_priority", True)))
        v.addWidget(self._docs_priority)
        v.addWidget(self._cap(
            "Activado: responde primero con lo que dicen tus documentos, cita la fuente "
            "y avisa cuando algo no está en ellos. Desactivado: son un apoyo más."))
        self._rebuild_docs()

        v.addWidget(self._cap("…o pega texto:"))
        self._paste = QTextEdit()
        self._paste.setFixedHeight(70)
        self._paste.setStyleSheet(_CHAT_STYLE)
        self._paste.setPlainText(course.pasted_text() if course else "")
        v.addWidget(self._paste)

        outer.addWidget(self._wrap_scroll(content), 1)

        btn = QWidget()
        row = QHBoxLayout(btn)
        row.setContentsMargins(16, 8, 16, 12)
        row.addStretch(1)
        cancel = QPushButton("Cancelar")
        cancel.setFocusPolicy(Qt.NoFocus)
        cancel.clicked.connect(self.reject)
        self._cancel_btn = cancel
        row.addWidget(cancel)
        self._save_btn = QPushButton("Guardar")
        self._save_btn.setObjectName("save")
        self._save_btn.clicked.connect(self._on_save)
        row.addWidget(self._save_btn)
        outer.addWidget(btn)

    def _cap(self, t):
        lbl = QLabel(t)
        lbl.setObjectName("cap")
        lbl.setWordWrap(True)
        return lbl

    # ── Términos ──
    def _rebuild_chips(self):
        while self._chips_flow.count():
            it = self._chips_flow.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for t in self._terms:
            chip = _Chip(t)
            chip.removed.connect(self._remove_term)
            self._chips_flow.addWidget(chip)
        self._chips_box.updateGeometry()
        self._clear_terms_btn.setVisible(bool(self._terms))

    def _add_term(self):
        have = {x.lower() for x in self._terms}   # dedupe insensible a mayúsculas (igual que la IA)
        for t in self._term_input.text().split(","):
            t = t.strip()
            if t and t.lower() not in have:
                self._terms.append(t)
                have.add(t.lower())
        self._term_input.clear()
        self._rebuild_chips()

    def _remove_term(self, t):
        if t in self._terms:
            self._terms.remove(t)
            self._rebuild_chips()

    def _clear_terms(self):
        if not self._terms:
            return
        self._terms = []
        self._rebuild_chips()
        self._show_gen_status("Términos vaciados. Se guardará al pulsar Guardar.")

    # ── Autogeneración de términos con IA ──
    def _on_generate(self):
        topic = self._topic.text().strip()
        if not topic:
            self._show_gen_status("Escribe primero el tema o curso arriba.")
            return
        if self._term_generator is None:
            self._show_gen_status("Autogeneración no disponible (configura tu LLM en ⚙).")
            return
        self._set_generating(True)
        self._show_gen_status("Generando términos con IA…")
        self._term_generator(topic, list(self._terms),
                             self._on_terms_generated, self._on_terms_error)

    def _on_terms_generated(self, terms):
        if self._closed:
            return   # el diálogo se cerró mientras generaba: no tocar nada
        self._set_generating(False)
        have = {t.lower() for t in self._terms}
        added = 0
        for t in terms:
            t = (t or "").strip()
            if t and t.lower() not in have:
                self._terms.append(t)
                have.add(t.lower())
                added += 1
        self._rebuild_chips()
        self._show_gen_status(
            f"Añadidos {added} términos. Quita con la ✕ los que no encajen."
            if added else "No se añadieron términos nuevos.")

    def _on_terms_error(self, msg):
        if self._closed:
            return
        self._set_generating(False)
        self._show_gen_status(f"No se pudieron generar: {msg}")

    def _set_generating(self, on):
        self._gen_btn.setEnabled(not on)
        # No permitir Guardar a medias (perdería los términos en vuelo); Cancelar sigue
        # activo para poder escapar si el LLM tarda. Al cerrar, el guard _closed protege.
        self._save_btn.setEnabled(not on)
        if on:
            self._gen_btn.setText("  Generando…")
            self._gen_btn.setIcon(spin("fa5s.spinner", self._gen_btn, "#ffffff"))
        else:
            self._gen_btn.setText("  Generar términos con IA")
            self._gen_btn.setIcon(icon("fa5s.magic", "#ffffff"))

    def done(self, result):
        # Mientras se adjuntan documentos el diálogo no se cierra (ni con Esc): el hilo
        # sigue escribiendo en el material y sus avisos necesitan estos widgets.
        if self._adding is not None:
            return
        # accept() y reject() pasan por aquí: marcar cerrado para que una generación
        # tardía (callback del worker) no opere sobre un diálogo ya cerrado.
        self._closed = True
        super().done(result)

    def _show_gen_status(self, text):
        self._gen_status.setText(text)
        self._gen_status.setVisible(True)

    # ── Documentos ──
    def _doc_card(self, name):
        card = QFrame()
        card.setStyleSheet("QFrame { background: #11141c; border: 1px solid #2a2e3a;"
                           " border-radius: 9px; }")
        h = QHBoxLayout(card)
        h.setContentsMargins(10, 7, 8, 7)
        h.setSpacing(10)
        ext = os.path.splitext(name)[1].lower()
        ic = QLabel()
        ic.setPixmap(icon(_FILE_ICONS.get(ext, "fa5s.file-alt"), "#7fb0ff").pixmap(18, 18))
        h.addWidget(ic)
        lbl = _ElideLabel(name)
        lbl.setStyleSheet("color: #e6e6e6; background: transparent; font-size: 13px;")
        h.addWidget(lbl, 1)
        # Cuánto texto se extrajo: delata un PDF escaneado (casi nada) o un documento
        # que una versión anterior guardó recortado.
        chars = self._course.doc_sizes().get(name, 0) if self._course else 0
        cut = bool(self._course) and name in self._course.legacy_truncated_docs()
        size = QLabel("recortado · vuelve a adjuntarlo" if cut
                      else f"{max(1, round(chars / 1000))} mil caracteres")
        size.setStyleSheet(f"color: {'#ffcc80' if cut else '#8a93a0'};"
                           " background: transparent; font-size: 11px;")
        h.addWidget(size)
        rm = QPushButton()
        rm.setIcon(icon("fa5s.trash", "#9aa3b0"))
        rm.setIconSize(QSize(13, 13))
        rm.setFixedSize(24, 24)
        rm.setFocusPolicy(Qt.NoFocus)
        rm.setStyleSheet("QPushButton { border: none; background: transparent; }"
                         " QPushButton:hover { background: #3a3f4d; border-radius: 6px; }")
        rm.clicked.connect(lambda: self._remove_doc(name))
        h.addWidget(rm)
        return card

    def _rebuild_docs(self):
        while self._docs_v.count():
            it = self._docs_v.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        names = self._course.doc_names() if self._course else []
        if not names:
            empty = self._cap("Ningún documento aún.")
            self._docs_v.addWidget(empty)
        else:
            for n in names:
                self._docs_v.addWidget(self._doc_card(n))

    def _remove_doc(self, name):
        if self._course is not None:
            self._course.remove_document(name)
            self._rebuild_docs()

    def _add_documents(self):
        if self._course is None or self._adding is not None:
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Elegir documentos del curso", "", _DOC_FILTER)
        if not paths:
            return
        worker = _AddDocsWorker(self._course, paths)
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_docs_progress)
        worker.finished.connect(self._on_docs_added)
        self._adding = (thread, worker)
        self._set_adding(True)
        thread.start()

    def _set_adding(self, on):
        for btn in (self._add_btn, self._save_btn, self._cancel_btn):
            btn.setEnabled(not on)

    def _on_docs_progress(self, text):
        self._docs_status.setStyleSheet("color: #9aa3b0;")
        self._docs_status.setText(text)
        self._docs_status.setVisible(True)

    def _on_docs_added(self, failed):
        thread, _worker = self._adding
        thread.quit()
        thread.wait()
        self._adding = None
        self._set_adding(False)
        self._rebuild_docs()
        # Un documento que no se pudo leer NO debe desaparecer en silencio: el usuario
        # creería que el asistente lo tiene.
        self._docs_status.setStyleSheet("color: #ff8a80;")
        self._docs_status.setText("No se pudo añadir — " + " · ".join(failed) if failed else "")
        self._docs_status.setVisible(bool(failed))

    def _on_save(self):
        self._settings.set("course_folder", self._course_input.currentText().strip())
        self._settings.set("course_topic", self._topic.text().strip())
        self._settings.set("course_terms", ", ".join(self._terms))
        self._settings.set("docs_priority", self._docs_priority.isChecked())
        if self._course is not None:
            self._course.set_pasted_text(self._paste.toPlainText())
        self.accept()


# ── Icono flotante (estado plegado) ─────────────────────────────────────────────

class SessionsDialog(_DarkDialog):
    """Explorador de sesiones guardadas: listar, previsualizar, exportar a .md, borrar
    y pedir el resumen de cualquiera de ellas. Lee los archivos de sessions/
    directamente; el resumen lo genera el controlador (ver `summary_requested`)."""

    summary_requested = pyqtSignal(str)   # ruta de la sesión a resumir

    def __init__(self, parent):
        super().__init__(parent)
        self.setMinimumSize(640, 440)
        self._sessions = []
        self._current = None          # ruta de la sesión seleccionada
        self._confirm_delete = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._header("Sesiones guardadas", "fa5s.folder-open"))

        body = QWidget()
        bl = QHBoxLayout(body)
        bl.setContentsMargins(14, 6, 14, 12)
        bl.setSpacing(10)

        self._list = QListWidget()
        self._list.setFixedWidth(250)
        self._list.setStyleSheet(
            "QListWidget { background: #11141c; color: #e6e6e6; border: 1px solid #2a2e3a;"
            " border-radius: 8px; padding: 4px; font-size: 12px; outline: none; }"
            " QListWidget::item { padding: 6px 8px; border-radius: 6px; }"
            " QListWidget::item:selected { background: #2980B9; }" + _SCROLLBAR)
        self._list.currentItemChanged.connect(self._on_select)
        bl.addWidget(self._list)

        right = QVBoxLayout()
        right.setSpacing(8)
        self._preview = QTextEdit()
        self._preview.setReadOnly(True)
        self._preview.setStyleSheet(
            "QTextEdit { background: #11141c; color: #e6e6e6; border: 1px solid #2a2e3a;"
            " border-radius: 8px; padding: 8px; font-size: 12px; }" + _SCROLLBAR)
        _enable_kinetic_scroll(self._preview)
        right.addWidget(self._preview, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self._export_btn = QPushButton("  Exportar .md")
        self._export_btn.setIcon(icon("fa5s.file-export", "#e6e6e6"))
        self._export_btn.setIconSize(QSize(13, 13))
        self._export_btn.setFocusPolicy(Qt.NoFocus)
        self._export_btn.clicked.connect(self._on_export)
        actions.addWidget(self._export_btn)
        self._summary_btn = QPushButton("  Generar resumen")
        self._summary_btn.setIcon(icon("fa5s.file-alt", "#e6e6e6"))
        self._summary_btn.setIconSize(QSize(13, 13))
        self._summary_btn.setFocusPolicy(Qt.NoFocus)
        self._summary_btn.setToolTip(
            "Crea el repaso de esta clase (aunque la hayas dado otro día). Si ya "
            "tenía resumen, genera uno nuevo.")
        self._summary_btn.clicked.connect(self._on_summary)
        actions.addWidget(self._summary_btn)
        self._delete_btn = QPushButton("  Borrar")
        self._delete_btn.setIcon(icon("fa5s.trash", "#ff8a80"))
        self._delete_btn.setIconSize(QSize(13, 13))
        self._delete_btn.setFocusPolicy(Qt.NoFocus)
        self._delete_btn.clicked.connect(self._on_delete)
        actions.addWidget(self._delete_btn)
        actions.addStretch(1)
        right.addLayout(actions)
        bl.addLayout(right, 1)

        root.addWidget(body, 1)
        self.resize(720, 480)
        self._reload()

    def _reload(self):
        self._list.clear()
        self._sessions = session_store.list_sessions()
        # Agrupar por curso conservando el orden por recencia (las sesiones ya vienen de
        # más nueva a más vieja, así que la primera aparición de un curso lo ancla arriba).
        groups = {}
        for s in self._sessions:
            groups.setdefault(s["course"] or "", []).append(s)
        first_real = None
        for course, sessions in groups.items():
            header = QListWidgetItem(f"📁 {course}" if course else "📁 Sin curso")
            header.setFlags(Qt.NoItemFlags)   # cabecera: no seleccionable
            header.setForeground(QColor("#7fb0ff"))
            self._list.addItem(header)
            for s in sessions:
                started = (s["started"] or s["name"]).replace("T", " ")
                topic = f" · {s['topic']}" if s["topic"] else ""
                kb = max(1, s["size"] // 1024)
                item = QListWidgetItem(f"    {started}{topic}  ({kb} KB)")
                item.setData(Qt.UserRole, s["path"])
                self._list.addItem(item)
                if first_real is None:
                    first_real = item
        if first_real is not None:
            self._list.setCurrentItem(first_real)
        else:
            self._current = None
            self._preview.setPlainText(
                "No hay sesiones guardadas todavía.\n\n"
                "Activa «Escuchar» en una clase para empezar a guardar la transcripción.")

    def _on_select(self, cur, _prev=None):
        self._reset_delete()
        if cur is None:
            return
        path = cur.data(Qt.UserRole)
        if not path:      # cabecera de curso: ignorar
            return
        self._current = path
        self._preview.setPlainText(self._render(self._current))

    @staticmethod
    def _render(path):
        data = session_store.read_session(path)
        meta = data["meta"]
        out = []
        if meta.get("topic"):
            out.append(f"Tema: {meta['topic']}")
        out.append(f"Inicio: {meta.get('started', '')}\n")
        for e in data["events"]:
            typ = e.get("type")
            if typ == "transcript":
                sp = e.get("speaker") or ""
                out.append(f"{sp}: {e['text']}" if sp else e["text"])
            elif typ == "qa":
                out.append(f"\n❓ {e.get('q', '')}\n💬 {e.get('a', '')}\n")
            elif typ == "summary":
                out.append(f"\n──── RESUMEN ────\n{e.get('text', '')}\n"
                           "─────────────────\n")
        return "\n".join(out).strip() or "(sesión vacía)"

    def _on_export(self):
        if not self._current:
            return
        base = os.path.splitext(os.path.basename(self._current))[0]
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar sesión a Markdown", base + ".md", "Markdown (*.md)")
        if not path:
            return
        try:
            session_store.export_markdown(self._current, path)
        except Exception as e:  # noqa: BLE001
            self._preview.append(f"\n[Error al exportar: {e}]")

    def _on_summary(self):
        if not self._current:
            return
        # El resumen tarda: se cierra el explorador para que se vea el progreso en el
        # chat, donde también se abrirá el repaso cuando esté listo.
        self.summary_requested.emit(self._current)
        self.accept()

    def _on_delete(self):
        if not self._current:
            return
        # Borrar es irreversible → confirmación en dos pasos con el mismo botón.
        if not self._confirm_delete:
            self._confirm_delete = True
            self._delete_btn.setText("  ¿Confirmar?")
            return
        session_store.delete_session(self._current)
        self._reset_delete()
        self._reload()

    def _reset_delete(self):
        self._confirm_delete = False
        self._delete_btn.setText("  Borrar")


# ── Ventana amplia del resumen (repaso detallado, .md / PDF) ────────────────────
class SummaryDialog(_DarkDialog):
    """El repaso completo NO cabe en el chat: aquí se lee cómodo (texto seleccionable,
    scroll nativo) y se descarga en .md (prioritario) o PDF fiel al render."""

    def __init__(self, parent, md_text, topic="", started="", course=""):
        super().__init__(parent)
        self._md = (md_text or "").strip()
        self._topic = (topic or "").strip()
        self._course = (course or "").strip()
        self.resize(700, 580)
        self.setMinimumSize(520, 400)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._header("Resumen de la clase", "fa5s.file-alt"))
        crumb = " / ".join(x for x in (self._course, self._topic) if x)
        subtitle = " · ".join(x for x in (crumb, started) if x)
        if subtitle:
            sub_row = QWidget()
            sl = QHBoxLayout(sub_row)
            sl.setContentsMargins(16, 0, 16, 8)
            sub = QLabel(subtitle)
            sub.setObjectName("cap")
            sl.addWidget(sub)
            outer.addWidget(sub_row)

        self._browser = QTextBrowser()
        self._browser.setOpenExternalLinks(False)
        self._browser.setHtml(_md_to_html(self._md))
        self._browser.setStyleSheet(
            "QTextBrowser { background: transparent; color: #e6e6e6; border: none;"
            " font-size: 13px; padding: 2px 16px; }" + _SCROLLBAR)
        _enable_kinetic_scroll(self._browser)
        outer.addWidget(self._browser, 1)

        btn = QWidget()
        row = QHBoxLayout(btn)
        row.setContentsMargins(16, 8, 16, 12)
        row.setSpacing(8)
        self._status = QLabel("")
        self._status.setObjectName("cap")
        row.addWidget(self._status, 1)
        for label, icon_name, slot in (
                ("  Copiar", "fa5s.copy", self._copy_all),
                ("  Guardar PDF", "fa5s.file-pdf", self._save_pdf)):
            b = QPushButton(label)
            b.setIcon(icon(icon_name))
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(slot)
            row.addWidget(b)
        save_md = QPushButton("  Guardar .md")
        save_md.setObjectName("save")
        save_md.setIcon(icon("fa5s.download", "#ffffff"))
        save_md.setFocusPolicy(Qt.NoFocus)
        save_md.clicked.connect(self._save_md)
        row.addWidget(save_md)
        outer.addWidget(btn)

    # ── Acciones ──
    def _flash(self, text):
        self._status.setText(text)
        QTimer.singleShot(4000, lambda: self._status.setText(""))

    def _default_name(self, ext):
        # Nombre único e identificable: resumen_<curso>_<tema>_<fecha>_<hora>. La hora
        # evita la colisión de dos clases el mismo día. Se propone en Documentos:
        # el cwd de una app instalada (Program Files / carpeta del launcher) no
        # es un lugar donde el usuario deba guardar archivos.
        parts = ["resumen"]
        if self._course:
            parts.append(session_store.slugify(self._course))
        if self._topic:
            parts.append(session_store.slugify(self._topic))
        parts.append(datetime.now().strftime("%Y-%m-%d_%H%M"))
        docs = os.path.join(os.path.expanduser("~"), "Documents")
        base = docs if os.path.isdir(docs) else os.path.expanduser("~")
        return os.path.join(base, "_".join(parts) + ext)

    def _copy_all(self):
        QApplication.clipboard().setText(self._md)
        self._flash("Copiado al portapapeles.")

    def _save_md(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Guardar resumen", self._default_name(".md"),
            "Markdown (*.md);;Texto (*.txt)")
        if not path:
            return
        try:
            front = session_store.obsidian_frontmatter(
                self._course, self._topic, datetime.now().strftime("%Y-%m-%d"))
            with open(path, "w", encoding="utf-8") as f:
                f.write(front + self._md + "\n")
            self._flash(f"Guardado: {os.path.basename(path)}")
        except Exception as e:  # noqa: BLE001
            self._flash(f"No se pudo guardar: {e}")

    def _save_pdf(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Guardar PDF", self._default_name(".pdf"), "PDF (*.pdf)")
        if not path:
            return
        try:
            from PyQt5.QtPrintSupport import QPrinter
        except ImportError:
            self._flash("Este PyQt5 no trae QtPrintSupport (necesario para PDF).")
            return
        try:
            from PyQt5.QtGui import QFont, QTextDocument
            # PDF CLARO y universal (paleta "print"): documento de estudio para abrir en
            # cualquier sitio o archivar (Obsidian), no una foto del tema oscuro de la app.
            # ScreenResolution mantiene los tamaños px del render; doc.print_ pagina solo.
            printer = QPrinter(QPrinter.ScreenResolution)
            printer.setOutputFormat(QPrinter.PdfFormat)
            printer.setOutputFileName(path)
            printer.setPageMargins(14, 14, 14, 14, QPrinter.Millimeter)
            doc = QTextDocument()
            doc.setDefaultFont(QFont("Segoe UI", 10))
            doc.setHtml(_md_to_html(self._md, palette="print"))
            doc.print_(printer)
            # print_ no reporta fallos (p. ej. PDF abierto en un visor): verificar en disco.
            if os.path.exists(path) and os.path.getsize(path) > 0:
                self._flash(f"PDF guardado: {os.path.basename(path)}")
            else:
                self._flash("No se pudo escribir el PDF (¿abierto en otro programa?).")
        except Exception as e:  # noqa: BLE001
            self._flash(f"No se pudo crear el PDF: {e}")
