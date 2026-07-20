"""
assistant.py — El "cerebro" del asistente: arma el prompt y llama al LLM.

No sabe qué proveedor hay detrás (eso lo resuelve llm_client). Su trabajo es:
  1. Tomar la pregunta del alumno + el contexto reciente de la clase.
  2. Construir el mensaje y enviarlo al LLM con el SYSTEM PROMPT adecuado.
  3. Devolver la respuesta (completa para el MVP; en streaming desde la Fase 2).

El SYSTEM PROMPT de abajo es la pieza que define el CARÁCTER del asistente —
qué tan corto responde, en qué formato, cómo trata lo que no sabe. Por eso es
tu aporte (ver el bloque marcado).
"""

import re

# ════════════════════════════════════════════════════════════════════════════
#  ★ TU APORTE (modo aprendizaje) — el SYSTEM PROMPT del modo reactivo ★
#
#  Esto decide cómo te ayuda el asistente cuando le preguntas en plena clase.
#  Es una decisión de UX tuya, no hay una única respuesta correcta. Considera:
#    · BREVEDAD: estás en clase y no puedes leer un muro de texto. ¿2-3 frases?
#      ¿la respuesta directa primero y luego 1 línea de porqué? ¿viñetas?
#    · TONO: tutor cercano que explica fácil vs. técnico y preciso.
#    · ANCLAJE: debe apoyarse en el "contexto de la clase" que se le pasa, y si
#      el contexto no alcanza, decir breve que no está seguro en vez de inventar.
#    · IDIOMA: español, claro y sin jerga innecesaria.
#
#  Abajo hay un punto de partida razonable: AJÚSTALO a tu gusto (≈5-12 líneas).
# ════════════════════════════════════════════════════════════════════════════
SYSTEM_PROMPT_REACTIVE = (
    "Eres un tutor privado que ayuda a un estudiante DURANTE una clase virtual en vivo. "
    "Recibes la transcripción reciente de la clase y una pregunta del estudiante.\n"
    "Reglas:\n"
    "1. Responde en español, MUY breve (2-4 frases). El estudiante no puede perder el hilo.\n"
    "2. Da primero la respuesta directa; luego, si ayuda, una sola frase de porqué o un ejemplo.\n"
    "3. Apóyate en el contexto de la clase. Si no es suficiente para responder con certeza, "
    "dilo en una línea y da tu mejor explicación general.\n"
    "4. Nada de relleno, saludos ni 'claro, con gusto'. Ve directo al grano."
)

# System prompt del modo PROACTIVO: cuando el profesor pregunta/define algo y el
# asistente ofrece ayuda sin que se lo pidan. Debe ser aún más breve (cabe de un vistazo).
SYSTEM_PROMPT_PROACTIVE = (
    "Eres el tutor de un estudiante en una clase EN VIVO. El profesor acaba de preguntar o "
    "introducir un concepto. DA LA RESPUESTA directamente —el contenido que el estudiante "
    "diría o necesita saber—, NO describas que el profesor preguntó algo.\n"
    "MAL: «El profesor te pregunta qué es una derivada.»\n"
    "BIEN: «Una derivada mide la tasa de cambio de una función; es la pendiente de su "
    "recta tangente.»\n"
    "Glanceable: máximo 2 frases SIEMPRE completas, en español, sin saludos ni relleno. Si "
    "el contexto no alcanza, no inventes: dilo en pocas palabras. Termina siempre la idea."
)

# System prompt del RESCATE / MODO FOCUS: la IA relee la transcripción reciente y
# encuentra lo último relevante del profesor (mejor que la heurística de detector.py).
SYSTEM_PROMPT_CATCHUP = (
    "Eres el tutor de un estudiante en una clase EN VIVO. Recibes la transcripción "
    "reciente. Detecta lo ÚLTIMO que el profesor preguntó o planteó a lo que el estudiante "
    "deba responder (aunque a la pregunta le falte el signo de interrogación). Tu trabajo "
    "es DARLE LA RESPUESTA al estudiante, como si se la sopleras para que la diga: el "
    "CONTENIDO, no una descripción.\n"
    "MAL: «El profesor te pregunta qué es la fotosíntesis.»\n"
    "BIEN: «La fotosíntesis es el proceso por el que las plantas convierten la luz en "
    "energía; ocurre en los cloroplastos.»\n"
    "Responde en español, breve y completo (2-4 frases), directo, sin saludos ni relleno. "
    "Si es un concepto y no una pregunta, explícalo igual de directo."
)

# System prompt del RESUMEN de fin de clase: relee toda la transcripción y genera un
# repaso para estudiar. Usa el modelo "deep" (a fondo) porque procesa mucho texto de una vez.
# Estructura basada en el método Cornell (notas + preguntas-guía + resumen) y en apuntes
# académicos efectivos: tablas de conceptos, bloques literales para fórmulas/código, citas
# textuales destacadas y autoevaluación — pensado para repasar y para archivar (Obsidian).
SYSTEM_PROMPT_SUMMARY = (
    "Eres un tutor que prepara APUNTES DE ESTUDIO completos y bien formateados de una "
    "clase, para repasar sin volver a escucharla. Recibes la transcripción completa. "
    "Devuelve, en español y en markdown RICO, con esta estructura:\n"
    "# <Título descriptivo de la clase>\n"
    "## Resumen ejecutivo\n2-3 párrafos: qué se trató, cómo se conectan los temas y qué "
    "es lo más importante.\n"
    "## Conceptos clave\nUna TABLA markdown: | Concepto | Definición | Ejemplo o nota |\n"
    "## Desarrollo por temas\nUn subtítulo (###) por tema, con la explicación amplia de "
    "lo expuesto: argumentos, ejemplos, pasos, advertencias. USA los recursos del "
    "markdown donde aporten: fórmulas, cálculos, sintaxis o pseudocódigo SIEMPRE en "
    "bloques ```; comparaciones o clasificaciones en tablas; y las frases textuales "
    "importantes del profesor como cita (> …).\n"
    "## Puntos clave para el examen\nViñetas con lo que más probablemente se evalúe "
    "(incluye lo que el profesor recalcó o repitió).\n"
    "## Autoevaluación\nTABLA markdown estilo Cornell: | Pregunta guía | Respuesta breve | "
    "— 5-8 preguntas basadas SOLO en lo dicho, de definición, comparación y aplicación.\n"
    "## Pendientes y avisos\nCasillas markdown (- [ ] tarea/fecha/tema anunciado). Omite "
    "la sección si no hubo.\n"
    "Reglas: sé FIEL a la transcripción (no inventes lo que no se trató; si un punto "
    "quedó a medias, dilo); omite secciones sin contenido; desarrolla con amplitud — "
    "estos apuntes sustituyen a re-escuchar la clase; sin saludos ni relleno."
)

# System prompt del ANALIZADOR DE DIAPOSITIVAS: el alumno captura la pantalla con la
# diapositiva del profesor y la IA la explica conectándola con lo que se está diciendo.
SYSTEM_PROMPT_SLIDE = (
    "Eres el tutor de un estudiante en una clase EN VIVO. Recibes la CAPTURA de pantalla "
    "de la diapositiva que el profesor está mostrando y la transcripción reciente de la "
    "clase. Explica la diapositiva en español:\n"
    "1. Qué muestra (tema central en una frase).\n"
    "2. Los conceptos, fórmulas, diagramas o datos que contiene, explicados claro "
    "(viñetas).\n"
    "3. Cómo conecta con lo que el profesor está diciendo, si el contexto lo permite.\n"
    "Breve y útil de un vistazo, sin relleno. Si algún texto de la imagen es ilegible, "
    "no lo inventes. Ignora elementos de la interfaz (barras, iconos, ventanas) que no "
    "sean parte de la diapositiva."
)

# System prompt del GENERADOR DE TÉRMINOS: a partir del nombre del curso, propone el
# vocabulario técnico para sesgar la transcripción (hotwords de Whisper / keyterm) hacia
# las palabras correctas. Salida ESTRICTA (solo la lista) para poder parsearla en chips.
# System prompt del CLASIFICADOR (Etapa 2 del detector): confirma o descarta los casos
# DUDOSOS de la heurística barata (detector.py) con el modelo rápido. Salida cerrada de
# una palabra y max_tokens mínimo: cuesta casi nada y evita sugerencias fuera de lugar.
SYSTEM_PROMPT_CLASSIFY = (
    "Clasificas fragmentos de la transcripción en vivo de una clase (la transcripción "
    "suele perder los signos de interrogación). Responde EXACTAMENTE una palabra:\n"
    "pregunta — el profesor pregunta o pide algo a los alumnos\n"
    "concepto — el profesor define o introduce un concepto\n"
    "nada — cualquier otra cosa (avisos, anécdotas, continuación del tema)"
)

SYSTEM_PROMPT_TERMS = (
    "Eres un experto que prepara el VOCABULARIO de una clase para mejorar la transcripción "
    "automática (sesgar el reconocedor de voz hacia los términos correctos). Dado el nombre "
    "de un curso o tema, devuelve los TÉRMINOS TÉCNICOS más probables que el profesor podría "
    "mencionar: conceptos clave, siglas, nombres propios, herramientas, metodologías y "
    "vocabulario especializado.\n"
    "Reglas de salida ESTRICTAS:\n"
    "1. SOLO la lista de términos separados por comas. Sin numeración, viñetas, "
    "explicaciones ni texto introductorio.\n"
    "2. Entre 18 y 25 términos, los más representativos.\n"
    "3. Cada término corto (1-4 palabras). Conserva siglas y nombres propios en su forma "
    "original (p. ej. TCP/IP, ITIL, Scrum, Kubernetes).\n"
    "4. En español salvo siglas/nombres propios/tecnicismos que no se traducen."
)


class Assistant:
    def __init__(self, llm_client, course=None, vision_llm=None):
        self._llm = llm_client
        self._course = course           # CourseContext o None
        # Cliente APARTE para visión: DeepSeek (el LLM principal del usuario) es solo
        # texto, así que las diapositivas van a un proveedor con visión (p. ej. Gemini).
        self._vision_llm = vision_llm

    def _course_prefix(self, query=None) -> str:
        """`query` (la pregunta del alumno o lo último dicho en clase) permite que, con
        material largo, el contexto traiga los fragmentos RELEVANTES vía BM25 en vez de
        los primeros 6000 caracteres (ver course_context.llm_context)."""
        if self._course is not None and self._course.has_content():
            return ("Material y contexto del curso (úsalo para responder con precisión):\n"
                    f"\"\"\"\n{self._course.llm_context(query=query)}\n\"\"\"\n\n")
        return ""

    @staticmethod
    def _tail(text, max_chars=400) -> str:
        """Últimos caracteres de la transcripción: la consulta de retrieval para los
        flujos sin pregunta explícita (proactivo, rescate, diapositivas)."""
        return (text or "").strip()[-max_chars:]

    def _build_user_message(self, question: str, context: str) -> str:
        ctx = (context or "").strip() or "(aún no hay transcripción de la clase)"
        return (
            f"{self._course_prefix(query=question)}"
            f"Contexto reciente de la clase (transcripción en vivo):\n"
            f'"""\n{ctx}\n"""\n\n'
            f"Pregunta del estudiante: {question}"
        )

    def _build_messages(self, question, context, history=None, slide=None):
        """Arma la lista multi-turno para el LLM: primero el historial de esta
        conversación (pares pregunta/respuesta EN CRUDO, sin repetir el material ni el
        contexto de clase para no inflar tokens) y, al final, el turno actual — que sí
        reinyecta el contexto reciente y el material del curso. Así las preguntas de
        seguimiento ("¿y por qué?") tienen memoria, pero cada respuesta sigue anclada en
        lo último que se dijo en clase. Si hay `slide` (última diapositiva capturada,
        formato neutro de llm_client), SOLO el turno actual va multimodal — el historial
        se queda en texto para no reenviar la imagen en cada turno."""
        msgs = []
        for q, a in (history or []):
            if q:
                msgs.append({"role": "user", "content": q})
            if a:
                msgs.append({"role": "assistant", "content": a})
        text = self._build_user_message(question, context)
        if slide is not None:
            text += ("\n\n(Adjunto la última diapositiva capturada de la clase por si "
                     "ayuda a responder.)")
            msgs.append({"role": "user",
                         "content": [{"type": "text", "text": text}, slide]})
        else:
            msgs.append({"role": "user", "content": text})
        return msgs

    def answer_reactive(self, question, context, max_tokens=500, deep=False, history=None,
                        slide=None) -> str:
        """Respuesta completa (sin streaming). `history` = [(pregunta, respuesta), …]."""
        return self._llm.complete(
            SYSTEM_PROMPT_REACTIVE,
            self._build_messages(question, context, history, slide=slide),
            max_tokens=max_tokens, deep=deep,
            timeout=60 if slide is not None else None)   # visión = payload y proceso lentos

    def stream_reactive(self, question, context, max_tokens=400, deep=False, history=None,
                        slide=None):
        """Respuesta en streaming token a token. `history` = [(pregunta, respuesta), …]."""
        yield from self._llm.stream(
            SYSTEM_PROMPT_REACTIVE,
            self._build_messages(question, context, history, slide=slide),
            max_tokens=max_tokens, deep=deep,
            timeout=60 if slide is not None else None)

    # ── Diapositivas (visión) ─────────────────────────────────────────────────
    def has_vision(self) -> bool:
        return self._vision_llm is not None and self._vision_llm.is_configured()

    def explain_slide(self, image, context, ocr_text="", max_tokens=1500, timeout=60) -> str:
        """Explica la diapositiva capturada (imagen en formato neutro de llm_client)
        anclándola en la transcripción reciente. Usa el cliente de VISIÓN; `ocr_text`
        (texto local de Windows.Media.Ocr) mejora la lectura de texto pequeño y, si NO
        hay proveedor de visión, permite explicar la diapositiva solo con el texto."""
        ctx = (context or "").strip() or "(aún no hay transcripción de la clase)"
        ocr_text = (ocr_text or "").strip()
        text = (
            f"{self._course_prefix(query=ocr_text or self._tail(ctx))}"
            f"Transcripción reciente de la clase:\n\"\"\"\n{ctx}\n\"\"\"\n\n"
        )
        if ocr_text:
            text += (f"Texto extraído de la diapositiva por OCR local (fiable para "
                     f"texto pequeño):\n\"\"\"\n{ocr_text[:2000]}\n\"\"\"\n\n")
        text += "Explica la diapositiva capturada."
        if self.has_vision():
            return self._vision_llm.complete(
                SYSTEM_PROMPT_SLIDE,
                [{"role": "user", "content": [{"type": "text", "text": text}, image]}],
                max_tokens=max_tokens, deep=False, timeout=timeout)
        if ocr_text:
            # Sin proveedor de visión: el LLM de texto explica a partir del OCR.
            return self._llm.complete(
                SYSTEM_PROMPT_SLIDE + "\n(No ves la imagen: explica a partir del texto "
                "OCR de la diapositiva y del contexto.)",
                [{"role": "user", "content": text}],
                max_tokens=max_tokens, deep=False, timeout=timeout)
        return self._llm.complete(
            SYSTEM_PROMPT_SLIDE,
            [{"role": "user", "content": [{"type": "text", "text": text}, image]}],
            max_tokens=max_tokens, deep=False, timeout=timeout)

    # ── Modo proactivo (Fase 3) ──────────────────────────────────────────────
    def classify_snippet(self, snippet, context="") -> str:
        """Etapa 2 del detector: el modelo rápido confirma o descarta un caso DUDOSO
        de la heurística. Devuelve "pregunta", "concepto" o "" (nada/ilegible)."""
        msg = (f"Últimas líneas de la clase:\n\"\"\"\n{self._tail(context)}\n\"\"\"\n\n"
               f"Fragmento a clasificar: \"{snippet}\"")
        raw = (self._llm.complete(
            SYSTEM_PROMPT_CLASSIFY,
            [{"role": "user", "content": msg}],
            max_tokens=5, deep=False) or "").strip().strip('."«»\'').lower()
        if raw.startswith("pregunta"):
            return "pregunta"
        if raw.startswith("concepto"):
            return "concepto"
        return ""

    def answer_proactive(self, trigger, context, kind="pregunta", max_tokens=256) -> str:
        ctx = (context or "").strip() or "(sin contexto)"
        que = "hizo esta pregunta" if kind == "pregunta" else "introdujo este concepto"
        msg = (
            f"{self._course_prefix(query=trigger)}"
            f"El profesor {que}: \"{trigger}\"\n\n"
            f"Contexto reciente de la clase:\n\"\"\"\n{ctx}\n\"\"\"\n\n"
            f"Responde directamente (dale el contenido al estudiante) en 1-3 frases."
        )
        return self._llm.complete(
            SYSTEM_PROMPT_PROACTIVE,
            [{"role": "user", "content": msg}],
            max_tokens=max_tokens, deep=False)

    # ── Rescate / modo focus ─────────────────────────────────────────────────
    def answer_catchup(self, context, auto=False, max_tokens=256) -> str:
        ctx = (context or "").strip() or "(sin transcripción)"
        extra = ("\n\nSi en este fragmento NO hay ninguna pregunta, petición ni nada a lo "
                 "que el estudiante deba responder, contesta EXACTAMENTE: NADA"
                 if auto else "")
        msg = (
            f"{self._course_prefix(query=self._tail(ctx))}"
            f"Transcripción reciente de la clase:\n\"\"\"\n{ctx}\n\"\"\"\n\n"
            f"Responde directamente lo último que preguntó o planteó el profesor "
            f"(dale el contenido).{extra}"
        )
        return self._llm.complete(
            SYSTEM_PROMPT_CATCHUP,
            [{"role": "user", "content": msg}],
            max_tokens=max_tokens, deep=False)

    # ── Resumen de fin de clase (repaso para estudiar) ───────────────────────
    def answer_summary(self, transcript, max_tokens=6000, timeout=180) -> str:
        """Genera el repaso detallado de toda la clase. Modelo profundo (deep), tope de
        salida amplio y timeout largo: un resumen rico de una clase de 2 h tarda en
        generarse mucho más que los 30 s por defecto del cliente."""
        ctx = (transcript or "").strip() or "(sin transcripción)"
        msg = (
            f"{self._course_prefix()}"
            f"Transcripción de la clase:\n\"\"\"\n{ctx}\n\"\"\"\n\n"
            f"Genera el repaso siguiendo el formato indicado."
        )
        return self._llm.complete(
            SYSTEM_PROMPT_SUMMARY,
            [{"role": "user", "content": msg}],
            max_tokens=max_tokens, deep=True, timeout=timeout)

    # ── Generador de términos técnicos (afina la transcripción) ──────────────
    def generate_terms(self, topic, existing=None, max_tokens=300) -> list:
        """A partir del nombre del curso/tema, pide al LLM la terminología técnica probable.
        Devuelve una lista de términos limpios (para mostrarlos como chips editables)."""
        topic = (topic or "").strip()
        if not topic:
            return []
        msg = f"Curso o tema: {topic}"
        avoid = ", ".join(t for t in (existing or []) if t)
        if avoid:
            msg += f"\nTérminos ya incluidos (NO los repitas): {avoid}"
        raw = self._llm.complete(
            SYSTEM_PROMPT_TERMS,
            [{"role": "user", "content": msg}],
            max_tokens=max_tokens, deep=False)
        return self._parse_terms(raw)

    @staticmethod
    def _parse_terms(raw) -> list:
        if not raw:
            return []
        out, seen = [], set()
        for part in re.split(r"[,\n;]+", raw):
            t = re.sub(r"^\s*(?:\d+[.)]\s*|[-*•]\s+)", "", part)  # quita numeración/viñetas
            t = t.strip().strip("\"'“”").rstrip(" .,;:").strip()
            if not (2 <= len(t) <= 40):
                continue
            k = t.lower()
            if k in seen:
                continue
            seen.add(k)
            out.append(t)
        return out[:30]
