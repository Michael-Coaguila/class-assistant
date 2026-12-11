"""Diálogo de ajustes (proveedores LLM/visión, STT, audio, comportamiento)."""

import logging

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from class_assistant.ui.dialogs import _DarkDialog

_log = logging.getLogger(__name__)


class SettingsDialog(_DarkDialog):
    """Diálogo modal que expone todo lo configurable, para que cualquier persona use la
    app sin tocar el código: dispositivos de audio, transcripción local o por API, y el
    modelo de IA (proveedor/clave/modelos). Persiste en settings al pulsar Guardar."""

    def __init__(self, parent, settings, outputs, inputs, course=None):
        super().__init__(parent)
        self._settings = settings
        self._course = course
        self.setMinimumWidth(430)
        self.resize(460, 620)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._header("Configuración", "fa5s.cog"))
        content = QWidget()
        v = QVBoxLayout(content)
        v.setContentsMargins(16, 6, 16, 14)
        v.setSpacing(8)

        # Aviso si alguna clave API guardada no se pudo descifrar (DPAPI liga las
        # claves al usuario de Windows: settings copiados de otro PC son ilegibles).
        if any(err == "ilegible" for err in settings.secret_errors().values()):
            v.addWidget(self._cap(
                "⚠ Alguna clave API guardada no se pudo descifrar (típico al copiar los "
                "ajustes desde otro PC u otro usuario de Windows). Vuelve a introducirla "
                "y pulsa Guardar."))

        # ── Audio ──
        v.addWidget(self._section("🔊  Dispositivos de audio"))
        v.addWidget(self._cap("Audio de la clase (salida)"))
        self._out = self._combo(outputs, settings.get("audio_device_index"))
        v.addWidget(self._out)
        v.addWidget(self._cap("Mi micrófono (entrada)"))
        self._mic = self._combo(inputs, settings.get("mic_device_index"))
        v.addWidget(self._mic)
        self._mic_echo = QCheckBox("Filtrar la voz del profesor que capte mi micrófono")
        self._mic_echo.setChecked(bool(settings.get("mic_echo_suppression", True)))
        v.addWidget(self._mic_echo)
        v.addWidget(self._cap(
            "Con altavoces, tu micrófono también oye la clase y lo transcribiría como si "
            "lo dijeras tú. Activado, se descarta lo que coincida con lo que acaba de "
            "decir el profesor. Con auriculares no hace falta."))

        # ── Transcripción (STT) ──
        v.addWidget(self._section("📝  Transcripción (voz → texto)"))
        self._stt_mode = QComboBox()
        self._fit_combo(self._stt_mode)
        self._stt_mode.addItem("En mi PC — local, gratis (necesita CPU/GPU buena)", "local")
        self._stt_mode.addItem("Por API en la nube — rápido, sin GPU", "cloud")
        self._stt_mode.setCurrentIndex(1 if settings.get("stt_backend") == "cloud" else 0)
        v.addWidget(self._stt_mode)

        # --- Local: modelo + dispositivo (solo en modo local) ---
        self._stt_local_model = QComboBox()
        self._fit_combo(self._stt_local_model)
        for label, val in (("Automático — turbo con GPU, small sin ella", "auto"),
                           ("tiny — el más rápido, menos preciso", "tiny"),
                           ("base", "base"),
                           ("small — equilibrio (recomendado en CPU)", "small"),
                           ("medium — más preciso, más lento", "medium"),
                           ("large-v3-turbo — preciso y rápido (necesita GPU)",
                            "large-v3-turbo"),
                           ("large-v3 — máxima precisión (necesita GPU)", "large-v3"),
                           ("distil-large-v3 — casi large, más rápido", "distil-large-v3")):
            self._stt_local_model.addItem(label, val)
        self._stt_local_model.setCurrentIndex(
            max(0, self._stt_local_model.findData(settings.get("stt_model", "auto"))))
        self._stt_device = QComboBox()
        self._fit_combo(self._stt_device)
        for label, val in (("Automático (GPU si hay; si no, CPU)", "auto"),
                           ("GPU (CUDA)", "cuda"), ("CPU", "cpu")):
            self._stt_device.addItem(label, val)
        self._stt_device.setCurrentIndex(
            max(0, self._stt_device.findData(settings.get("stt_device", "auto"))))
        self._stt_local_rows = [
            self._cap("Modelo local"), self._stt_local_model,
            self._cap("Dispositivo"), self._stt_device,
        ]
        for w_ in self._stt_local_rows:
            v.addWidget(w_)

        # --- Nube: proveedor + preajuste + URL/clave/modelo (solo en modo nube) ---
        self._stt_provider = QComboBox()
        self._fit_combo(self._stt_provider)
        self._stt_provider.addItem("OpenAI-compatible (OpenAI, Groq…)", "openai")
        self._stt_provider.addItem("Deepgram (Nova-3)", "deepgram")
        self._stt_provider.setCurrentIndex(
            max(0, self._stt_provider.findData(settings.get("stt_cloud_provider", "openai"))))
        # Preajustes: (etiqueta, proveedor, url, modelo). url="" = endpoint fijo (Deepgram).
        self._stt_presets = [
            ("— Personalizado —", None, None, None),
            ("Groq · whisper-large-v3-turbo (más barato)", "openai",
             "https://api.groq.com/openai/v1", "whisper-large-v3-turbo"),
            ("Groq · whisper-large-v3", "openai",
             "https://api.groq.com/openai/v1", "whisper-large-v3"),
            ("OpenAI · gpt-4o-transcribe (máxima precisión)", "openai",
             "https://api.openai.com/v1", "gpt-4o-transcribe"),
            ("Deepgram · nova-3 (mejor WER + en vivo)", "deepgram", "", "nova-3"),
        ]
        self._stt_preset = QComboBox()
        self._fit_combo(self._stt_preset)
        for i, item in enumerate(self._stt_presets):
            self._stt_preset.addItem(item[0], i)
        self._stt_preset.currentIndexChanged.connect(self._apply_stt_preset)

        self._stt_url = self._line(settings.get("stt_cloud_base_url", ""))
        self._stt_key = self._line(settings.get("stt_cloud_api_key", ""), password=True)
        self._stt_model = self._line(settings.get("stt_cloud_model", ""))
        self._stt_url_cap = self._cap("URL del API (ej. https://api.openai.com/v1)")
        self._stt_cloud_rows = [
            self._cap("Privacidad: en modo nube, el audio de la clase se envía al "
                      "proveedor elegido para transcribirlo."),
            self._cap("Proveedor de nube"), self._stt_provider,
            self._cap("Preajuste (autocompleta proveedor, URL y modelo)"), self._stt_preset,
            self._stt_url_cap, self._stt_url,
            self._cap("Clave de API"), self._stt_key,
            self._cap("Modelo (ej. whisper-large-v3, gpt-4o-transcribe, nova-3)"), self._stt_model,
        ]
        for w_ in self._stt_cloud_rows:
            v.addWidget(w_)
        self._stt_provider.currentIndexChanged.connect(self._sync_stt)
        self._stt_provider.currentIndexChanged.connect(self._on_stt_provider_changed)

        # --- Avanzado (VAD): segmenta la voz; aplica tanto a local como a nube ---
        self._vad_silence = QSpinBox()
        self._vad_silence.setRange(200, 3000)
        self._vad_silence.setSingleStep(50)
        self._vad_silence.setSuffix(" ms")
        self._vad_silence.setValue(int(settings.get("vad_min_silence_ms") or 700))
        self._vad_maxutt = QSpinBox()
        self._vad_maxutt.setRange(4, 40)
        self._vad_maxutt.setSuffix(" s")
        self._vad_maxutt.setValue(int(float(settings.get("vad_max_utterance_s") or 14)))
        self._stt_vad_rows = [
            self._cap("Avanzado — Silencio para cerrar la frase (más = menos cortes a media frase)"),
            self._vad_silence,
            self._cap("Avanzado — Duración máxima por fragmento (menos = trocea los monólogos)"),
            self._vad_maxutt,
        ]
        for w_ in self._stt_vad_rows:
            v.addWidget(w_)

        self._stt_mode.currentIndexChanged.connect(self._sync_stt)
        self._sync_stt()

        # ── LLM ──
        v.addWidget(self._section("🤖  Modelo de IA (respuestas)"))
        v.addWidget(self._cap(
            "Privacidad: para generar las respuestas, la transcripción de la clase, tus "
            "preguntas y el material del curso se envían al proveedor de IA configurado "
            "(un servicio en la nube)."))
        self._llm_provider = QComboBox()
        self._fit_combo(self._llm_provider)
        for label, val in (("OpenAI-compatible (DeepSeek, OpenAI, OpenRouter…)", "openai"),
                           ("Claude (Anthropic)", "anthropic"),
                           ("Google Gemini", "gemini")):
            self._llm_provider.addItem(label, val)
        self._llm_provider.setCurrentIndex(
            max(0, self._llm_provider.findData(settings.get("llm_provider", "openai"))))
        v.addWidget(self._llm_provider)
        self._llm_url = self._line(settings.get("llm_base_url", ""))
        self._llm_key = self._line(settings.get("llm_api_key", ""), password=True)
        self._llm_fast = self._line(settings.get("llm_model_fast", ""))
        self._llm_deep = self._line(settings.get("llm_model_deep", ""))
        v.addWidget(self._cap("URL base (solo OpenAI-compatible; ej. https://api.deepseek.com)"))
        v.addWidget(self._llm_url)
        v.addWidget(self._cap("Clave de API"))
        v.addWidget(self._llm_key)
        v.addWidget(self._cap("Modelo rápido (en vivo)"))
        v.addWidget(self._llm_fast)
        v.addWidget(self._cap("Modelo a fondo (preguntas difíciles)"))
        v.addWidget(self._llm_deep)

        # ── Visión (capturas de pantalla) ──
        v.addWidget(self._section("🖼  Visión (capturas) · respaldo"))
        v.addWidget(self._cap(
            "Las capturas las responde primero tu modelo rápido de arriba si ve imágenes "
            "(DeepSeek-Flash sí). Este proveedor es el respaldo: se usa cuando el modelo "
            "principal no admite imágenes o falla. Google Gemini tiene nivel gratuito "
            "(crea la clave en aistudio.google.com)."))
        self._vis_provider = QComboBox()
        self._fit_combo(self._vis_provider)
        for label, val in (("Google Gemini (gratuito)", "gemini"),
                           ("OpenAI-compatible (OpenAI, OpenRouter…)", "openai"),
                           ("Claude (Anthropic)", "anthropic")):
            self._vis_provider.addItem(label, val)
        self._vis_provider.setCurrentIndex(
            max(0, self._vis_provider.findData(settings.get("vision_provider", "gemini"))))
        v.addWidget(self._vis_provider)
        self._vis_key = self._line(settings.get("vision_api_key", ""), password=True)
        self._vis_model = self._line(settings.get("vision_model", ""))
        self._vis_url = self._line(settings.get("vision_base_url", ""))
        v.addWidget(self._cap("Clave de API de visión"))
        v.addWidget(self._vis_key)
        v.addWidget(self._cap("Modelo con visión (ej. gemini-2.5-flash)"))
        v.addWidget(self._vis_model)
        v.addWidget(self._cap("URL base (solo OpenAI-compatible)"))
        v.addWidget(self._vis_url)

        # ── Historial de clases ──
        v.addWidget(self._section("💾  Historial de clases"))
        self._sessions_enabled = QCheckBox(
            "Guardar cada clase (transcripción y preguntas) en mi equipo")
        self._sessions_enabled.setChecked(bool(settings.get("sessions_enabled", True)))
        v.addWidget(self._sessions_enabled)
        self._retention = QSpinBox()
        self._retention.setRange(0, 3650)
        self._retention.setSuffix(" días")
        self._retention.setSpecialValueText("Conservar todo")
        self._retention.setValue(int(settings.get("session_retention_days", 0) or 0))
        v.addWidget(self._cap("Borrar automáticamente las clases guardadas con más de… "
                              "(en 0: conservar todo)"))
        v.addWidget(self._retention)
        wipe = QPushButton("Borrar todo el historial…")
        wipe.setObjectName("danger")
        wipe.setFocusPolicy(Qt.NoFocus)
        wipe.clicked.connect(self._on_wipe_history)
        v.addWidget(wipe)

        # ── Actualizaciones ──
        v.addWidget(self._section("🔄  Actualizaciones"))
        self._update_check = QCheckBox("Buscar actualizaciones automáticamente")
        self._update_check.setChecked(bool(settings.get("update_check_enabled", True)))
        v.addWidget(self._update_check)
        v.addWidget(self._cap(
            "Al detectar una versión nueva se descarga en segundo plano y se aplica "
            "al reiniciar la app. Solo afecta a la app instalada (no al modo desarrollo)."))

        outer.addWidget(self._wrap_scroll(content), 1)

        # ── Botones (siempre visibles, fuera del área desplazable) ──
        btn = QWidget()
        row = QHBoxLayout(btn)
        row.setContentsMargins(16, 8, 16, 12)
        row.addStretch(1)
        cancel = QPushButton("Cancelar")
        cancel.setFocusPolicy(Qt.NoFocus)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        save = QPushButton("Guardar")
        save.setObjectName("save")
        save.clicked.connect(self._on_save)
        row.addWidget(save)
        outer.addWidget(btn)

    # ── helpers ──
    def _section(self, text):
        lbl = QLabel(text)
        lbl.setObjectName("section")
        return lbl

    def _cap(self, text):
        lbl = QLabel(text)
        lbl.setObjectName("cap")
        lbl.setWordWrap(True)
        return lbl

    def _line(self, text, password=False):
        e = QLineEdit(text or "")
        if password:
            e.setEchoMode(QLineEdit.Password)
        return e

    @staticmethod
    def _fit_combo(c):
        # Que el ítem más largo NO imponga el ancho mínimo del combo (desbordaría el panel);
        # el desplegable sí muestra el texto completo.
        c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        c.setMinimumContentsLength(10)

    @staticmethod
    def _combo(devices, cur):
        c = QComboBox()
        SettingsDialog._fit_combo(c)
        c.addItem("Predeterminado de Windows", None)
        sel = 0
        for pos, (idx, name) in enumerate(devices, start=1):
            c.addItem(name, idx)
            if cur is not None and idx == cur:
                sel = pos
        c.setCurrentIndex(sel)
        return c

    def _sync_stt(self):
        cloud = self._stt_mode.currentData() == "cloud"
        for w_ in self._stt_local_rows:
            w_.setVisible(not cloud)
        for w_ in self._stt_cloud_rows:
            w_.setVisible(cloud)
        # Deepgram tiene un endpoint fijo: su fila de URL no aplica.
        if cloud and self._stt_provider.currentData() == "deepgram":
            self._stt_url_cap.setVisible(False)
            self._stt_url.setVisible(False)

    def _on_stt_provider_changed(self):
        # Al cambiar de proveedor, sustituir un modelo que claramente es del OTRO
        # proveedor (evita mandar "whisper-1" a Deepgram o "nova-3" a OpenAI).
        prov = self._stt_provider.currentData()
        cur = self._stt_model.text().strip().lower()
        if prov == "deepgram" and (not cur or cur.startswith(
                ("whisper", "gpt-", "gpt4", "distil"))):
            self._stt_model.setText("nova-3")
        elif prov == "openai" and cur.startswith("nova"):
            self._stt_model.setText("whisper-large-v3")

    def _apply_stt_preset(self):
        idx = self._stt_preset.currentData()
        if idx is None:
            return
        _label, provider, url, model = self._stt_presets[idx]
        if provider is None:      # "Personalizado": no tocar nada
            return
        self._stt_provider.setCurrentIndex(
            max(0, self._stt_provider.findData(provider)))   # dispara _sync_stt
        if url:
            self._stt_url.setText(url)
        if model:
            self._stt_model.setText(model)


    def _on_wipe_history(self):
        from PyQt5.QtWidgets import QMessageBox

        from class_assistant import session_store
        resp = QMessageBox.question(
            self, "Borrar historial",
            "Se borrarán TODAS las clases guardadas (transcripciones, preguntas y "
            "resúmenes). Los .md que hayas exportado no se tocan.\n\n¿Continuar?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if resp != QMessageBox.Yes:
            return
        n = session_store.delete_all_sessions()
        QMessageBox.information(self, "Historial borrado",
                                f"Se borraron {n} clase(s) guardada(s).")

    def _on_save(self):
        s = self._settings
        s.set("audio_device_index", self._out.currentData())
        s.set("mic_device_index", self._mic.currentData())
        s.set("mic_echo_suppression", self._mic_echo.isChecked())
        s.set("stt_backend", self._stt_mode.currentData())
        s.set("stt_model", self._stt_local_model.currentData())
        s.set("stt_device", self._stt_device.currentData())
        s.set("stt_cloud_provider", self._stt_provider.currentData())
        s.set("stt_cloud_base_url", self._stt_url.text().strip())
        s.set("stt_cloud_api_key", self._stt_key.text().strip())
        # Sin modelo: cada proveedor aplica su predeterminado (whisper-1 / nova-3).
        s.set("stt_cloud_model", self._stt_model.text().strip())
        s.set("vad_min_silence_ms", int(self._vad_silence.value()))
        s.set("vad_max_utterance_s", int(self._vad_maxutt.value()))
        s.set("llm_provider", self._llm_provider.currentData())
        s.set("llm_base_url", self._llm_url.text().strip())
        s.set("llm_api_key", self._llm_key.text().strip())
        s.set("llm_model_fast", self._llm_fast.text().strip())
        s.set("llm_model_deep", self._llm_deep.text().strip())
        s.set("vision_provider", self._vis_provider.currentData())
        s.set("vision_api_key", self._vis_key.text().strip())
        s.set("vision_model", self._vis_model.text().strip() or "gemini-2.5-flash")
        s.set("vision_base_url", self._vis_url.text().strip())
        s.set("sessions_enabled", self._sessions_enabled.isChecked())
        s.set("session_retention_days", int(self._retention.value()))
        s.set("update_check_enabled", self._update_check.isChecked())
        if any(err == "no_cifrada" for err in s.secret_errors().values()):
            from PyQt5.QtWidgets import QMessageBox
            QMessageBox.warning(
                self, "Clave no guardada",
                "No se pudo cifrar la clave API con DPAPI, así que NO se guardó en disco "
                "(la app la usará solo durante esta sesión y habrá que reintroducirla). "
                "Suele indicar un problema con pywin32; revisa el log.")
        self.accept()


# ── FlowLayout: acomoda los chips en varias líneas ──────────────────────────────
