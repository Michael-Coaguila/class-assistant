# Asistente de clase (`class-assistant`)

Tutor privado de escritorio que **escucha tu clase virtual en Chrome** (solo cuando tú
lo permites), la **transcribe en vivo en español** y te ayuda como un asesor al lado:

- **A demanda** — le preguntas "¿a qué se refiere con X?" y responde corto y **en vivo
  (streaming)**, anclado en lo que se acaba de decir en clase. Con **memoria**: puedes
  encadenar preguntas de seguimiento ("¿y por qué?"). Botón **🧠 A fondo** para usar el
  modelo profundo en las preguntas difíciles.
- **Proactivo** — cuando el profesor pregunta o introduce un concepto, sugiere una
  explicación breve (con anti-spam).
- **Alimentable** — puedes cargarle material previo del curso (sílabo, apuntes).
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

Pendiente/ideas: contexto por recuperación (RAG) del material largo, clasificador
proactivo con LLM, lectura de diapositivas en pantalla (OCR), reintentos de red.

## Requisitos

- Windows 11, Python 3.12 (recomendado vía `uv`).
- GPU NVIDIA opcional (acelera la transcripción local).

## Instalación y ejecución

> ⚠️ **El entorno virtual NO debe vivir dentro de OneDrive.** Contiene ~2 GB de DLLs
> nativas (torch, ctranslate2); OneDrive interfiere con su carga y desperdicia sincronización.
> Por eso el venv va en una ruta local: `C:\Users\<tú>\.venvs\class-assistant`.

```powershell
# Crear el entorno FUERA de OneDrive e instalar todo:
uv venv "C:\Users\maico\.venvs\class-assistant" --python 3.12
uv pip install --python "C:\Users\maico\.venvs\class-assistant\Scripts\python.exe" `
    -r "C:\Users\maico\OneDrive\Documentos\Claude\class-assistant\requirements.txt"
```

Ejecutar (desde la carpeta del proyecto):

```powershell
.\run.ps1
```

`run.ps1` lanza la app con ese entorno. El icono aparece en la bandeja del sistema;
**Ctrl+Shift+A** muestra/oculta la ventana.

> **Nota técnica (Windows):** `main.py` precarga el stack nativo (torch/ctranslate2/
> onnxruntime) **antes** de importar PyQt5. Si se importa Qt primero, la carga de esas
> DLLs falla con `WinError 1114`. No cambies ese orden.

## Configuración del LLM

Tienes dos formas de configurarlo:

- **Desde la app (recomendado):** botón **⚙ Configuración** en la barra superior —
  proveedor, clave, modelos, dispositivos de audio y transcripción local/nube.
- **Editando el JSON:** el archivo `class_assistant_settings.json` (junto a `main.py`)
  **se crea solo** la primera vez que ejecutas la app. Ábrelo y pon tu proveedor + clave:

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
LLM) tiene tests con `pytest` (sin GPU ni red):

```powershell
uv pip install --python "C:\Users\maico\.venvs\class-assistant\Scripts\python.exe" -r requirements-dev.txt
"C:\Users\maico\.venvs\class-assistant\Scripts\python.exe" -m pytest
```
