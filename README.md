# Asistente de clase (`class-assistant`)

Tutor privado de escritorio que **escucha tu clase virtual en Chrome** (solo cuando tú
lo permites), la **transcribe en vivo en español** y te ayuda como un asesor al lado:

- **A demanda** — le preguntas "¿a qué se refiere con X?" y responde corto y **en vivo
  (streaming)**, anclado en lo que se acaba de decir en clase. Con **memoria**: puedes
  encadenar preguntas de seguimiento ("¿y por qué?"). Botón **🧠 A fondo** para usar el
  modelo profundo en las preguntas difíciles.
- **Proactivo** — cuando el profesor pregunta o introduce un concepto, sugiere una
  explicación breve (con anti-spam).
- **Alimentable** — le cargas el material del curso (PDF, Word, PowerPoint, Excel, CSV,
  imágenes) y, con **Priorizar mis documentos**, responde primero con él citando
  documento, página, diapositiva u hoja.
- **Ve lo que ves** — lee las diapositivas de la pantalla (OCR) y explica capturas.
- **Guarda la clase** — cada sesión (transcripción + preguntas) se guarda sola; puedes
  generar un **📄 resumen** para estudiar y explorar/exportar clases pasadas a Markdown.

Ventana **flotante, semitransparente, redimensionable y siempre al frente**, para
vigilarla de reojo sin perder el hilo.

## Estado

Construcción por fases (ver `..\..\..\.claude\plans\lo-que-se-quiere-toasty-bonbon.md`):

- **Fase 0 — Andamiaje:** ventana flotante con botón *Escuchar*, caja de preguntas,
  opacidad, bandeja y hotkey global. ✅
- **Fase 1 — MVP:** audio (WASAPI loopback) → Silero VAD → Whisper local
  (`faster-whisper`) → la transcripción se muestra en vivo; escribes una pregunta y el
  LLM responde anclado en lo recién dicho. ✅
- **Fase 2 — Streaming + memoria:** las respuestas aparecen palabra a palabra; se
  renderiza markdown (negrita, viñetas, `código`) y puedes copiar cualquier respuesta;
  memoria conversacional para preguntas de seguimiento. ✅
- **Fase 3 — Proactividad y rescate:** sugerencias automáticas, botón *Rescate* y *Modo
  focus*, material del curso (sílabo/apuntes/PDF/DOCX) y generación de vocabulario. ✅
- **Fase 4 — Sesiones:** guardado automático de cada clase, resumen para estudiar y
  explorador de sesiones con exportación a Markdown. ✅
- **Fase 5 — STT en la nube:** transcripción por API compatible con OpenAI (opcional). ✅

Después del primer release (v1.0.0), una ronda de mejora en cuatro fases:

- **Mejora 1 — Seguridad:** actualizador endurecido, claves API con DPAPI sin
  alternativas en claro y aviso de privacidad al usar un LLM en la nube. ✅
- **Mejora 2 — Robustez:** reintentos de red, retención configurable de sesiones (por
  defecto se conserva todo) y tests de decisión y workers. ✅
- **Mejora 3 — Comprensión del curso:** recuperación BM25 del material largo,
  clasificador proactivo con LLM y OCR de diapositivas en pantalla. ✅
- **Mejora 4 — Arquitectura:** búsqueda BM25 en el historial de clases (backend) y
  ventana principal dividida en paneles. ✅

**v1.1.0 — ronda de calidad:**

- Respuestas completas: sin razonamiento en las tareas en vivo (DeepSeek V4 gastaba los
  tokens pensando), continuación de respuestas cortadas y aviso si una se corta.
- Material del curso: modo *Priorizar mis documentos* (material completo al LLM, con
  citas; mapa + BM25 si no cabe); PowerPoint, Excel, CSV e imágenes; `.doc/.ppt/.xls`
  vía Office; OCR de PDF escaneados y de diapositivas que son imagen; tablas de Word.
- Lectura de documentos endurecida: se rechazan zip bombs y archivos de Office
  disfrazados; sin macros, vínculos ni contenido externo.
- Detección: filtro de muletillas y logística, preguntas a mitad de enunciado y cola de
  candidatos; *Rescate* y *Focus* no repiten lo ya dicho.
- Transcripción: detecta la GPU y usa `large-v3-turbo` (cae a CPU con aviso); eco del
  profesor en el micrófono decidido por texto; sigue al dispositivo de audio
  predeterminado de Windows.
- Proveedor de respaldo: si el LLM principal cae (503, timeouts), responde el de visión.
- Interfaz: chat que se adapta al redimensionar, desplegable de cursos y resumen diferido.

Pendiente/ideas: interfaz para la búsqueda en el historial de clases.

## Requisitos

- Windows 11, Python 3.12 (recomendado vía `uv`).
- GPU NVIDIA opcional (acelera la transcripción local).
- Microsoft Office opcional: solo para leer los formatos antiguos `.doc/.ppt/.xls`.

## Instalación (usuarios)

Descarga `ClassAssistant-Setup-<versión>.exe` desde el repositorio de releases y
ejecútalo (no requiere permisos de administrador). La app se actualiza sola: al
detectar una versión nueva la descarga en segundo plano y se aplica al reiniciar.
Tus datos (configuración, sesiones) viven en `%APPDATA%\ClassAssistant` y
sobreviven a actualizaciones y reinstalaciones.

## Desarrollo: instalación y ejecución

> ⚠️ **El entorno virtual NO debe vivir dentro de OneDrive.** Contiene ~2 GB de DLLs
> nativas (torch, ctranslate2); OneDrive interfiere con su carga y desperdicia sincronización.
> Por eso el venv va en una ruta local: `C:\Users\<tú>\.venvs\class-assistant`.

```powershell
# Crear el entorno FUERA de OneDrive e instalar todo (desde la carpeta del proyecto):
uv venv "C:\Users\<tú>\.venvs\class-assistant" --python 3.12
uv pip install --python "C:\Users\<tú>\.venvs\class-assistant\Scripts\python.exe" `
    -r requirements.txt
```

**Transcripción con GPU (opcional, NVIDIA).** Con el modelo en «Automático», la app usa
`large-v3-turbo` en la tarjeta gráfica (más preciso y unas 4 veces más rápido que
`small` en CPU) si encuentra las librerías de CUDA. Se instalan aparte porque pesan
~2 GB y el instalador distribuible es solo-CPU:

```powershell
uv pip install --python "C:\Users\<tú>\.venvs\class-assistant\Scripts\python.exe" `
    nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"
```

Sin ellas (o si la GPU falla al arrancar) la app sigue en CPU con `small` y lo avisa.

Ejecutar (desde la carpeta del proyecto):

```powershell
.\run.ps1
```

`run.ps1` lanza `python -m class_assistant` con ese entorno. El icono aparece en la
bandeja del sistema; **Ctrl+Shift+A** muestra/oculta la ventana.

> **Nota técnica (Windows):** `class_assistant/main.py` precarga el stack nativo
> (torch/ctranslate2/onnxruntime) **antes** de importar PyQt5. Si se importa Qt primero,
> la carga de esas DLLs falla con `WinError 1114`. No cambies ese orden.

## Estructura del código

```
class_assistant/          el paquete de la app
  main.py                 arranque: preload nativo, bandeja, hotkey, updater
  controller.py           AppController: orquesta UI ↔ audio/STT/LLM
  workers.py              workers QThread (transcripción, respuestas, resumen…)
  updater.py              actualización automática vía GitHub Releases
  settings.py             persistencia en %APPDATA% (claves API cifradas con DPAPI)
  audio_capture.py, vad.py, transcriber.py            pipeline de audio → texto
  transcript_buffer.py, transcript_filter.py          ventana de contexto y limpieza
  detector.py, decision.py                             cuándo intervenir (proactivo, eco)
  llm_client.py, assistant.py                          acceso a LLMs (sin SDKs) y respaldo
  session_store.py, course_context.py                  sesiones y material del curso
  retrieval.py                                         búsqueda BM25 (material e historial)
  ocr.py, office_convert.py, slide_utils.py            OCR y conversión de Office
  ui/                     interfaz PyQt5
    overlay.py            ventana flotante principal
    panels/               barra de control, transcripción, chat y marco
    dialogs.py            curso, sesiones, resumen
    settings_dialog.py    configuración
    widgets.py, theme.py, icons.py
packaging/                instalador y runtime embebido
  build_runtime.py        CPython embeddable + dependencias (torch CPU)
  launcher.py             arranca la versión más nueva instalada en app\<v>\
  installer.iss           Inno Setup (per-user, sin UAC)
  build_all.ps1           build completo: runtime + instalador + zip + manifest
tests/                    pytest, sin GPU ni red
```

## Releases (mantenedor)

1. Sube la versión en `class_assistant/_version.py`.
2. `git tag vX.Y.Z && git push --tags`.
3. GitHub Actions (`release.yml`) corre tests, construye el instalador y publica
   `Setup.exe` + `app-<v>.zip` + `manifest.json` en el repo público
   `class-assistant-releases`. Las instalaciones lo detectan solas (checkbox
   "Buscar actualizaciones" en Configuración; repo en el setting `update_repo`).
   Si solo cambió código, el update pesa KB; si cambiaron dependencias
   (`RUNTIME_VERSION` distinto), el updater baja el instalador completo.

Build local: `powershell -File packaging\build_all.ps1` (requiere Inno Setup 6;
construye fuera de OneDrive, en `%LOCALAPPDATA%\class-assistant-build`).

## Configuración del LLM

Tienes dos formas de configurarlo:

- **Desde la app (recomendado):** botón **⚙ Configuración** en la barra superior —
  proveedor, clave, modelos, dispositivos de audio y transcripción local/nube.
- **Editando el JSON:** el archivo `%APPDATA%\ClassAssistant\class_assistant_settings.json`
  **se crea solo** la primera vez que ejecutas la app. Ábrelo y pon tu proveedor + clave
  (al guardar desde la app, las claves se cifran con DPAPI, ligadas a tu usuario de Windows):

| Campo | Para qué |
|---|---|
| `llm_provider` | `anthropic` (Claude), `openai` (ChatGPT/compatible) o `gemini` |
| `llm_api_key` | tu clave de API del proveedor elegido |
| `llm_model_fast` | modelo rápido para respuestas en vivo |
| `llm_model_deep` | modelo a fondo para preguntas difíciles |
| `llm_base_url` | solo para OpenAI-compatible: OpenRouter, Ollama, LM Studio… |

Ya viene **preconfigurado para DeepSeek** (compatible con OpenAI): solo pega tu clave de
DeepSeek en `llm_api_key` y listo.

Ejemplos por proveedor:

- **DeepSeek (por defecto)** — `"llm_provider": "openai"`,
  `"llm_base_url": "https://api.deepseek.com"`, `"llm_model_fast": "deepseek-v4-flash"`,
  `"llm_model_deep": "deepseek-v4-pro"`.
- **Claude** — `"llm_provider": "anthropic"`, `"llm_base_url": ""`,
  `"llm_model_fast": "claude-haiku-4-5-20251001"`, `"llm_model_deep": "claude-sonnet-4-6"`.
- **OpenAI** — `"llm_provider": "openai"`, modelo según tu cuenta (ej. una variante *mini*
  para rápido y la insignia para a fondo).
- **Gemini** — `"llm_provider": "gemini"`, una variante *flash* para rápido y *pro* para a fondo.
- **OpenRouter (una clave para los tres)** — `"llm_provider": "openai"`,
  `"llm_base_url": "https://openrouter.ai/api/v1"`, y el modelo en formato `proveedor/modelo`.

El **proveedor de visión** (en Configuración, por defecto Gemini) explica las capturas
cuando el modelo principal no admite imágenes y hace de **respaldo**: si el proveedor
principal cae a mitad de clase, las respuestas siguen llegando por él.

Tu clave nunca sale de tu máquina salvo hacia el proveedor que elijas. El audio, con STT
local, no sale nunca.

## Cómo se ve cuando funciona

1. Reproduce tu clase en una pestaña de Chrome (silencia lo demás).
2. Pulsa **Escuchar**: el punto rojo parpadea y empiezan a aparecer líneas de transcripción.
3. Escribe *"¿a qué se refiere con [término]?"* y el asistente responde palabra a palabra,
   anclado en lo que se acaba de decir. Encadena "¿y por qué?" para profundizar; usa 🧠
   **A fondo** para preguntas difíciles y 🧹 para empezar una conversación nueva.
4. Al terminar, pulsa 📄 (**Resumen**) para un repaso de la clase, o 📁 (**Sesiones**) para
   revisar/exportar clases anteriores.

## Desarrollo / tests

La lógica pura (limpieza de transcripción, detección, buffer, sesiones, markdown, cliente
LLM, migración de settings, updater) tiene tests con `pytest` (sin GPU ni red):

```powershell
uv run pytest      # usa el entorno del proyecto (uv sync) y pyproject.toml
uv run ruff check .
```

En CI (`.github/workflows/ci.yml`) corren en cada push.
