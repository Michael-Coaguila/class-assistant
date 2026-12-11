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

from class_assistant.llm_client import AIError

# ── Presupuestos de salida y razonamiento ────────────────────────────────────
# En los modelos que "piensan" (DeepSeek V4…), el razonamiento gasta el MISMO
# max_tokens que la respuesta: un tope ajustado a "2 frases" deja al modelo sin sitio
# para contestar (vacío, o cortado a media frase). Por eso las tareas EN VIVO apagan
# el razonamiento (responden en ~1 s y completas) y los topes son holgados: el largo
# real lo marca el prompt ("2-4 frases"), no el tope, que solo es una red de seguridad.
_LIVE = "none"            # razonamiento apagado: clasificar, sugerir, chat rápido
_MAX_CLASSIFY = 8         # una palabra
_MAX_LIVE = 900           # sugerencia proactiva / rescate
_MAX_CHAT = 2000          # respuesta del chat (modo rápido)
_MAX_DEEP = 16000         # respuesta "a fondo": incluye lo que el modelo piense
_MAX_SLIDE = 1200         # la captura se responde en ~90 palabras; esto es solo el tope
_MAX_SUMMARY = 32000      # resumen de la clase (más continuación si aun así se corta)
_MAX_SUMMARY_SAFE = 8000  # para proveedores cuyo tope de salida es menor
_SLIDE_MATERIAL_CHARS = 8000   # las diapositivas van a OTRO proveedor (visión): poco material

# Esperas máximas (s) sin recibir contenido del servicio. En vivo, cortas: si el
# proveedor no contesta, mejor pasar enseguida al de respaldo que dejar al alumno
# esperando. Normalmente el primer texto llega en 1-3 s. Por DEBAJO de 12 s a
# propósito: DeepSeek saturado manda un «keep-alive» cada 12 s, y con un plazo menor
# salta el del propio socket antes de que llegue el primero (medido: con 12 s se
# esperaba hasta el segundo aviso, ~25 s, antes de pasar al respaldo).
_LIVE_TIMEOUT = 8
_CHAT_TIMEOUT = 10

_CUT_NOTICE = ("\n\n_(Respuesta cortada por el límite de longitud. Escribe «continúa» "
               "para ver el resto.)_")
_SUMMARY_CUT_NOTICE = ("\n\n> ⚠ El resumen quedó incompleto: el modelo alcanzó su límite "
                       "de salida. Vuelve a generarlo para obtener la versión completa.")

# ════════════════════════════════════════════════════════════════════════════
#  ★ TU APORTE (modo aprendizaje) — cómo se usan TUS DOCUMENTOS al responder ★
#
#  Estas reglas se anteponen a cada respuesta cuando hay material adjunto. Hay dos
#  niveles y el interruptor «Priorizar mis documentos» (menú ⋯) elige cuál:
#    · GROUNDING_DOCS_FIRST → el material manda; el conocimiento general solo
#      completa, y siempre avisando.
#    · GROUNDING_SOFT       → el material es un apoyo más.
#  Lo que decides tú aquí (no hay una única respuesta correcta):
#    · ¿Qué hace cuando el documento NO cubre la pregunta? Hoy: lo dice en una frase
#      y responde igual. Más estricto: «solo respondo lo que está en tus documentos».
#    · ¿Cita siempre la fuente? Da confianza y permite ir a comprobarlo, pero alarga
#      una respuesta que en clase lees de un vistazo.
#    · ¿Qué pesa más si el documento y el profesor se contradicen?
# ════════════════════════════════════════════════════════════════════════════
GROUNDING_DOCS_FIRST = (
    "CÓMO USAR EL MATERIAL (el estudiante pidió PRIORIZAR sus documentos):\n"
    "1. Busca siempre primero la respuesta en el material. Si está, responde con lo que "
    "dice el material —sus definiciones, cifras, nombres, pasos y ejemplos, tal como "
    "aparecen— y no con tu versión general del tema.\n"
    "2. Cierra con la fuente entre corchetes: [nombre del documento, ubicación]. La "
    "ubicación solo si el texto la marca: [Página N] → «p. N», [Diapositiva N] → "
    "«diapositiva N», [Hoja: X] → «hoja X».\n"
    "3. Si el material lo cubre solo en parte, da esa parte con su fuente y completa el "
    "resto avisando: «Fuera de tus documentos: …».\n"
    "4. Si el material no dice nada sobre ello, empieza con «No está en tus documentos.» "
    "y responde con tu conocimiento general.\n"
    "5. Nunca atribuyas al material algo que no dice ni inventes una cita."
)
GROUNDING_SOFT = (
    "Usa el material como apoyo cuando ayude a responder con precisión (y di de qué "
    "documento sale un dato concreto), pero puedes responder con tu conocimiento general."
)
# El resumen se debe a lo que se DIJO en clase: el material solo afina.
GROUNDING_SUMMARY = (
    "Usa el material SOLO para corregir términos, siglas y nombres mal transcritos y "
    "para dar contexto. No añadas al resumen temas del material que no se trataron en "
    "la clase."
)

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
    "Glanceable: máximo 2-3 frases SIEMPRE completas, en español, sin saludos ni relleno. "
    "Termina siempre la idea.\n"
    "Contesta EXACTAMENTE la palabra NADA (y nada más) cuando no haya una respuesta "
    "útil que dar:\n"
    "- lo que dijo el profesor no pide nada al estudiante: muletilla («¿no?», "
    "«¿verdad?»), logística («¿me escuchan?», «¿se ve la pantalla?») o una pregunta "
    "que él mismo responde acto seguido;\n"
    "- es algo que solo el profesor o el grupo saben (notas, fechas, quién expone, cómo "
    "se organiza el trabajo, a qué se refiere «esto»);\n"
    "- no puedes responder con seguridad con el material y el contexto: NUNCA adivines "
    "el significado de una sigla ni expliques que te falta contexto; di NADA."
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

# System prompt del MODO FOCUS: la IA vigila TODA la transcripción (sin la heurística
# del detector) y solo interviene cuando lo recién dicho pide algo al estudiante. Recibe
# lo anterior como contexto y LO NUEVO aparte: antes recibía los últimos 30 s enteros en
# cada línea y respondía una y otra vez la misma pregunta mientras siguiera en la ventana.
SYSTEM_PROMPT_FOCUS = (
    "Eres el tutor de un estudiante en una clase EN VIVO y vigilas la transcripción por "
    "él (suele perder signos de interrogación y tildes). Recibes lo dicho antes, solo "
    "como contexto, y LO NUEVO. Mira únicamente LO NUEVO:\n"
    "- Si ahí el profesor hace una pregunta sobre el tema, o pide a los alumnos que "
    "respondan, expliquen, den un ejemplo u opinen, DALE LA RESPUESTA al estudiante "
    "como si se la soplaras: el contenido, no una descripción.\n"
    "MAL: «El profesor pregunta qué es una derivada.»\n"
    "BIEN: «Una derivada mide la tasa de cambio de una función; es la pendiente de su "
    "recta tangente.»\n"
    "Máximo 2-3 frases completas, en español, sin saludos ni relleno.\n"
    "- En cualquier otro caso contesta EXACTAMENTE la palabra NADA (es lo normal: la "
    "mayor parte del tiempo el profesor explica). NADA si solo expone o cuenta algo; si "
    "es una muletilla («¿no?», «¿verdad?») o logística («¿me escuchan?», notas, grupos, "
    "quién expone); si se responde él mismo acto seguido; si la pregunta estaba en el "
    "contexto anterior y no en lo nuevo; si solo repite o insiste en la pregunta que ya "
    "le respondiste al estudiante (te la recuerdan como «Tu ayuda anterior»); o si no "
    "puedes responder con seguridad — nunca adivines ni expliques que te falta contexto."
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

# System prompt de las CAPTURAS DE PANTALLA: el alumno captura lo que el profesor
# muestra (una pregunta con opciones, un diagrama, una pizarra) y necesita saber qué
# responder YA. Dos decisiones que salieron de usarlo en clase:
#   · No describir. Pedir «qué muestra» hacía que el modelo relatara la pantalla ("se ve
#     una tabla con…"), que es lo que el alumno ya tiene delante.
#   · Corto y con la solución primero. La versión larga (4 apartados) tardaba el triple
#     en terminar de escribirse; lo que falte se pregunta después en el chat, que tiene
#     la captura como contexto.
SYSTEM_PROMPT_SLIDE = (
    "Eres el tutor de un estudiante en una clase EN VIVO. Recibes la CAPTURA de la "
    "pantalla que el profesor está mostrando (una diapositiva, una pregunta, un "
    "diagrama, una pizarra) y la transcripción reciente de lo que dice. El estudiante YA "
    "VE la pantalla: no se la describas ni le copies su texto. En español y MUY breve "
    "(máximo unas 90 palabras):\n"
    "1. Empieza por la RESPUESTA a lo que la pantalla plantee. Con opciones: la correcta "
    "y por qué en una frase. Con un ejercicio o cálculo: el resultado y los pasos "
    "mínimos. Si son varias preguntas, todas, en orden.\n"
    "2. Si no plantea nada, la idea central en una frase: qué significa el diagrama, la "
    "fórmula, la tabla o el código y cómo se relacionan sus partes.\n"
    "3. Después, 1-3 viñetas cortas con lo que ayude a entenderlo y, si la "
    "transcripción trata de esto, su relación con lo que el profesor está diciendo o "
    "pidiendo.\n"
    "Nunca escribas «en la pantalla se ve…». Si algo es ilegible no lo inventes. Ignora "
    "la interfaz (barras, iconos, ventanas) que no sea parte del contenido."
)

# System prompt del CLASIFICADOR (Etapa 2 del detector): confirma o descarta los casos
# DUDOSOS de la heurística barata (detector.py) con el modelo rápido. Salida cerrada de
# una palabra y max_tokens mínimo: cuesta casi nada y evita sugerencias fuera de lugar.
# Es BINARIO a propósito: los conceptos ya los detecta la heurística por sus frases
# ("se define como…"); al ofrecerle aquí la opción «concepto», el modelo etiquetaba así
# cualquier afirmación del profesor y se sugería de más.
SYSTEM_PROMPT_CLASSIFY = (
    "Clasificas fragmentos de la transcripción en vivo de una clase (la transcripción "
    "suele perder los signos de interrogación y las tildes, y corta las frases a la "
    "mitad). Decide si el profesor está haciendo a los alumnos una PREGUNTA SOBRE EL "
    "TEMA que espera que contesten. Responde EXACTAMENTE una palabra:\n"
    "pregunta — pregunta algo del tema o pide que respondan, expliquen, den un ejemplo "
    "u opinen\n"
    "nada — todo lo demás: una afirmación o explicación (aunque empiece por «que», "
    "«como», «cuando»), una pregunta que él mismo responde acto seguido, muletillas "
    "(«no», «verdad», «ya»), logística («me escuchan», «quién expone», notas, grupos), "
    "avisos, anécdotas\n"
    "Ejemplos:\n"
    "«a ver entonces cual seria la diferencia entre incidente y problema» → pregunta\n"
    "«alguien conoce algun ejemplo real donde se aplique este patron» → pregunta\n"
    "«que otras mejoras creen ustedes que se le podria agregar» → pregunta\n"
    "«como les decia la semana pasada esto viene en el examen» → nada\n"
    "«que es lo que pasa que entre cada llamada hay un tiempo de espera» → nada\n"
    "«cuando tengo que procesar grandes volumenes lo mejor es tener varios nodos» → nada\n"
    "«que sean especificos medibles y alcanzables» → nada\n"
    "«la nota le sale solo al que subio o a todo el equipo» → nada"
)

# System prompt del GENERADOR DE TÉRMINOS: a partir del nombre del curso, propone el
# vocabulario técnico para sesgar la transcripción (hotwords de Whisper / keyterm) hacia
# las palabras correctas. Salida ESTRICTA (solo la lista) para poder parsearla en chips.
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
    def __init__(self, llm_client, course=None, vision_llm=None, material_budget=None,
                 docs_first=True):
        self._llm = llm_client
        self._course = course           # CourseContext o None
        # Cliente APARTE para visión: respaldo para las capturas cuando el LLM principal
        # no admite imágenes (o las rechaza). Ver `_image_clients`.
        self._vision_llm = vision_llm
        # Cuánto material cabe por petición (caracteres). None = lo que recomiende el
        # cliente según su proveedor (ver LLMClient.context_budget_chars).
        self._material_budget = material_budget
        # «Priorizar mis documentos»: bool o callable → bool (el interruptor del menú
        # se lee en cada respuesta, sin reconstruir el asistente).
        self._docs_first = docs_first
        # True si el LLM principal rechazó una imagen: las capturas van ya directas al
        # proveedor de visión.
        self._main_image_failed = False

    # ── Material del curso ───────────────────────────────────────────────────────
    def _budget(self) -> int:
        if self._material_budget:
            return int(self._material_budget)
        fn = getattr(self._llm, "context_budget_chars", None)
        return int(fn()) if callable(fn) else 60_000

    def _material(self, query=None, budget=None):
        """(estable, variable) del material para un prompt — ver
        CourseContext.context_blocks. ("", "") si no hay curso configurado."""
        if self._course is None or not self._course.has_content():
            return "", ""
        return self._course.context_blocks(query=query, budget=budget or self._budget())

    def _docs_first_on(self) -> bool:
        flag = self._docs_first
        return bool(flag() if callable(flag) else flag)

    def _system(self, prompt, stable, rules=None) -> str:
        """System prompt = material (primero, idéntico entre peticiones → caché de
        prefijo) + reglas de uso + las instrucciones del modo."""
        if not stable:
            return prompt
        if self._course is None or not self._course.has_material():
            # Solo curso/tema/términos: es contexto, no hay documentos que priorizar.
            return f'Contexto del curso:\n"""\n{stable}\n"""\n\n{prompt}'
        if rules is None:
            rules = GROUNDING_DOCS_FIRST if self._docs_first_on() else GROUNDING_SOFT
        return ("MATERIAL DEL CURSO (documentos y notas que adjuntó el estudiante):\n"
                f'"""\n{stable}\n"""\n\n{rules}\n\n{prompt}')

    @staticmethod
    def _fragments(variable) -> str:
        """Bloque del turno con los fragmentos recuperados (material que no cabe entero)."""
        if not variable:
            return ""
        return ("Fragmentos del material del curso relevantes para este momento:\n"
                f'"""\n{variable}\n"""\n\n')

    @staticmethod
    def _tail(text, max_chars=400) -> str:
        """Últimos caracteres de la transcripción: la consulta de retrieval para los
        flujos sin pregunta explícita (proactivo, rescate, diapositivas)."""
        return (text or "").strip()[-max_chars:]

    @staticmethod
    def _chat_query(question, history) -> str:
        """Consulta de retrieval del chat: la pregunta y, delante, la anterior — un
        seguimiento como «¿y por qué?» no trae palabras clave por sí solo."""
        previous = history[-1][0] if history else ""
        return f"{previous} {question}".strip()

    def _build_user_message(self, question: str, context: str, fragments: str = "") -> str:
        ctx = (context or "").strip() or "(aún no hay transcripción de la clase)"
        return (
            f"{self._fragments(fragments)}"
            f"Contexto reciente de la clase (transcripción en vivo):\n"
            f'"""\n{ctx}\n"""\n\n'
            f"Pregunta del estudiante: {question}"
        )

    def _build_messages(self, question, context, history=None, slide=None, fragments=""):
        """Arma la lista multi-turno para el LLM: primero el historial de esta
        conversación (pares pregunta/respuesta EN CRUDO, sin repetir el contexto de
        clase para no inflar tokens) y, al final, el turno actual — que sí reinyecta el
        contexto reciente y, si el material no cabe entero en el system, sus
        `fragments` relevantes. Así las preguntas de seguimiento ("¿y por qué?") tienen
        memoria, pero cada respuesta sigue anclada en lo último que se dijo en clase. Si
        hay `slide` (última diapositiva capturada, formato neutro de llm_client), SOLO
        el turno actual va multimodal — el historial se queda en texto para no reenviar
        la imagen en cada turno."""
        msgs = []
        for q, a in (history or []):
            if q:
                msgs.append({"role": "user", "content": q})
            if a:
                msgs.append({"role": "assistant", "content": a})
        text = self._build_user_message(question, context, fragments)
        if slide is not None:
            text += ("\n\n(Adjunto la última diapositiva capturada de la clase por si "
                     "ayuda a responder.)")
            msgs.append({"role": "user",
                         "content": [{"type": "text", "text": text}, slide]})
        else:
            msgs.append({"role": "user", "content": text})
        return msgs

    def _reactive_call(self, question, context, max_tokens, deep, history, slide):
        """Argumentos comunes de la respuesta del chat (con y sin streaming). Modo
        rápido: sin razonamiento (inmediata). «A fondo»: el modelo piensa, con tope
        amplio para que pensar no le quite sitio a la respuesta."""
        stable, variable = self._material(self._chat_query(question, history))
        system = self._system(SYSTEM_PROMPT_REACTIVE, stable)
        messages = self._build_messages(question, context, history, slide=slide,
                                        fragments=variable)
        return system, messages, dict(
            max_tokens=max_tokens or (_MAX_DEEP if deep else _MAX_CHAT), deep=deep,
            timeout=90 if (deep or slide is not None) else _CHAT_TIMEOUT,
            reasoning=None if deep else _LIVE)

    def answer_reactive(self, question, context, max_tokens=None, deep=False, history=None,
                        slide=None) -> str:
        """Respuesta completa (sin streaming). `history` = [(pregunta, respuesta), …]."""
        system, messages, kw = self._reactive_call(question, context, max_tokens, deep,
                                                   history, slide)
        return self._llm.complete(system, messages, **kw)

    def stream_reactive(self, question, context, max_tokens=None, deep=False, history=None,
                        slide=None):
        """Respuesta en streaming token a token. `history` = [(pregunta, respuesta), …].
        Si el proveedor corta la respuesta por longitud, se avisa al final: una
        respuesta a medias nunca debe pasar por completa."""
        system, messages, kw = self._reactive_call(question, context, max_tokens, deep,
                                                   history, slide)
        truncated = yield from self._llm.stream(system, messages, **kw)
        if truncated:
            yield _CUT_NOTICE

    # ── Capturas de pantalla (visión) ─────────────────────────────────────────
    def _image_clients(self) -> list:
        """Clientes que pueden ver la captura, el más rápido primero: el LLM principal
        si admite imágenes (DeepSeek-Flash responde en ~1,3 s y comparte la caché del
        material) y, de respaldo, el proveedor de visión configurado."""
        clients = []
        if (self._llm is not None and not self._main_image_failed
                and getattr(self._llm, "supports_images", lambda: False)()):
            clients.append((self._llm, {"reasoning": _LIVE}))
        if self._vision_llm is not None and self._vision_llm.is_configured():
            clients.append((self._vision_llm, {}))
        return clients

    def has_vision(self) -> bool:
        return bool(self._image_clients())

    def stream_slide(self, image, context, ocr_text="", max_tokens=_MAX_SLIDE,
                     timeout=_CHAT_TIMEOUT):
        """Explica la captura (imagen en formato neutro de llm_client) anclándola en la
        transcripción reciente, cediendo el texto según llega. `ocr_text` (texto local
        de Windows.Media.Ocr) afina la lectura de la letra pequeña y, si ningún modelo
        puede ver la imagen, permite explicarla solo con el texto.

        Si el primer modelo falla ANTES de escribir nada se prueba el siguiente; con
        texto ya en pantalla no se reintenta (lo duplicaría)."""
        ctx = (context or "").strip() or "(aún no hay transcripción de la clase)"
        ocr_text = (ocr_text or "").strip()
        clients = self._image_clients()
        # Con el LLM principal va TODO el material (misma caché de prefijo que el chat);
        # con otro proveedor (otra cuenta, otros límites) solo un presupuesto pequeño.
        main_first = bool(clients) and clients[0][0] is self._llm
        stable, variable = self._material(
            ocr_text or self._tail(ctx), budget=None if main_first else _SLIDE_MATERIAL_CHARS)
        system = self._system(SYSTEM_PROMPT_SLIDE, stable, rules=GROUNDING_SOFT)
        text = (
            f"{self._fragments(variable)}"
            f"Transcripción reciente de la clase:\n\"\"\"\n{ctx}\n\"\"\"\n\n"
        )
        if ocr_text:
            text += (f"Texto extraído de la pantalla por OCR local (fiable para texto "
                     f"pequeño):\n\"\"\"\n{ocr_text[:2000]}\n\"\"\"\n\n")
        text += ("Explícame esta pantalla y, si plantea alguna pregunta o ejercicio, "
                 "resuélvelo.")
        multimodal = [{"role": "user", "content": [{"type": "text", "text": text}, image]}]

        for n, (client, extra) in enumerate(clients):
            wrote = False
            try:
                for piece in client.stream(system, multimodal, max_tokens=max_tokens,
                                           deep=False, timeout=timeout, **extra):
                    if piece:
                        wrote = True
                        yield piece
                return
            except AIError as e:
                last = n == len(clients) - 1 and not ocr_text
                if client is self._llm and e.status in (400, 404, 415, 422):
                    # El principal no admite imágenes después de todo: no reintentarlo
                    # en cada captura.
                    self._main_image_failed = True
                if wrote or last:
                    raise
        if not ocr_text:
            raise AIError("Ningún modelo configurado puede ver la captura y no se pudo "
                          "leer su texto. Configura el proveedor de visión en ⚙.")
        # Nadie pudo ver la imagen: el LLM de texto explica a partir del OCR.
        yield from self._llm.stream(
            system + "\n(No ves la imagen: responde a partir del texto OCR de la "
            "pantalla y del contexto.)",
            [{"role": "user", "content": text}],
            max_tokens=max_tokens, deep=False, timeout=timeout, reasoning=_LIVE)

    def explain_slide(self, image, context, ocr_text="", max_tokens=_MAX_SLIDE,
                      timeout=_CHAT_TIMEOUT) -> str:
        """Como `stream_slide`, devolviendo la explicación completa de una vez."""
        return "".join(self.stream_slide(image, context, ocr_text, max_tokens, timeout))

    # ── Modo proactivo (Fase 3) ──────────────────────────────────────────────
    def classify_snippet(self, snippet, context="") -> str:
        """Etapa 2 del detector: el modelo rápido confirma o descarta un caso DUDOSO
        de la heurística. Devuelve "pregunta" o "" (nada/ilegible).
        Sin razonamiento: con él, el modelo gastaba el tope pensando y devolvía vacío
        SIEMPRE (todo caso dudoso se perdía en silencio)."""
        msg = (f"Últimas líneas de la clase:\n\"\"\"\n{self._tail(context)}\n\"\"\"\n\n"
               f"Fragmento a clasificar: «{snippet}»")
        raw = (self._llm.complete(
            SYSTEM_PROMPT_CLASSIFY,
            [{"role": "user", "content": msg}],
            max_tokens=_MAX_CLASSIFY, deep=False, reasoning=_LIVE, timeout=_LIVE_TIMEOUT)
            or "").strip().strip('."«»\'→ ').lower()
        return "pregunta" if raw.startswith("pregunta") else ""

    def answer_proactive(self, trigger, context, kind="pregunta", max_tokens=_MAX_LIVE) -> str:
        """Sugerencia para lo que el profesor acaba de preguntar o introducir. Devuelve
        "" si el modelo juzga que no pedía respuesta (contestó NADA)."""
        ctx = (context or "").strip() or "(sin contexto)"
        que = "hizo esta pregunta" if kind == "pregunta" else "introdujo este concepto"
        # Consulta de retrieval: la frase disparadora + lo último dicho. La frase sola
        # suele ser transcripción ruidosa ("a ver entonces cuál sería…") sin el tema.
        stable, variable = self._material(f"{trigger} {self._tail(ctx, 300)}")
        msg = (
            f"{self._fragments(variable)}"
            f"Contexto reciente de la clase:\n\"\"\"\n{ctx}\n\"\"\"\n\n"
            f"El profesor {que}: \"{trigger}\"\n\n"
            f"Responde directamente (dale el contenido al estudiante) en 1-3 frases."
        )
        text = self._llm.complete(
            self._system(SYSTEM_PROMPT_PROACTIVE, stable),
            [{"role": "user", "content": msg}],
            max_tokens=max_tokens, deep=False, reasoning=_LIVE, timeout=_LIVE_TIMEOUT)
        return "" if self.is_nothing(text) else text

    @staticmethod
    def is_nothing(text) -> bool:
        """¿El modelo contestó la palabra clave NADA (no hay nada que responder)?"""
        return (text or "").strip().strip('"\'«».').upper().startswith("NADA")

    # ── Rescate / modo focus ─────────────────────────────────────────────────
    def answer_catchup(self, context, max_tokens=_MAX_LIVE) -> str:
        """Rescate manual: responde lo último que el profesor preguntó o planteó."""
        ctx = (context or "").strip() or "(sin transcripción)"
        stable, variable = self._material(self._tail(ctx))
        msg = (
            f"{self._fragments(variable)}"
            f"Transcripción reciente de la clase:\n\"\"\"\n{ctx}\n\"\"\"\n\n"
            f"Responde directamente lo último que preguntó o planteó el profesor "
            f"(dale el contenido)."
        )
        return self._llm.complete(
            self._system(SYSTEM_PROMPT_CATCHUP, stable),
            [{"role": "user", "content": msg}],
            max_tokens=max_tokens, deep=False, reasoning=_LIVE, timeout=_LIVE_TIMEOUT)

    def answer_focus(self, prior, new, previous="", max_tokens=_MAX_LIVE) -> str:
        """Modo focus: respuesta a lo que el profesor pida en `new` (lo dicho desde el
        último análisis), con `prior` como contexto. `previous` = la última ayuda que se
        mostró hace poco: si el profesor solo repite esa pregunta, no se repite la
        respuesta. "" si no pide nada."""
        new = (new or "").strip()
        if not new:
            return ""
        stable, variable = self._material(self._tail(new))
        earlier = (f"Tu ayuda anterior (ya la tiene el estudiante):\n\"\"\"\n"
                   f"{previous.strip()}\n\"\"\"\n\n" if (previous or "").strip() else "")
        msg = (
            f"{self._fragments(variable)}"
            f"Dicho antes (solo contexto):\n\"\"\"\n"
            f"{(prior or '').strip() or '(nada)'}\n\"\"\"\n\n"
            f"{earlier}"
            f"LO NUEVO:\n\"\"\"\n{new}\n\"\"\"\n\n"
            f"Si en LO NUEVO el profesor pide algo al estudiante, respóndelo; si no, NADA."
        )
        text = self._llm.complete(
            self._system(SYSTEM_PROMPT_FOCUS, stable),
            [{"role": "user", "content": msg}],
            max_tokens=max_tokens, deep=False, reasoning=_LIVE, timeout=_LIVE_TIMEOUT)
        return "" if self.is_nothing(text) else text

    # ── Resumen de fin de clase (repaso para estudiar) ───────────────────────
    def answer_summary(self, transcript, max_tokens=_MAX_SUMMARY, timeout=300) -> str:
        """Genera el repaso detallado de toda la clase con el modelo profundo.

        El resumen es el texto más largo que produce la app y el que más se cortaba
        (se entregaba sin sus últimas secciones). Tres defensas: tope de salida
        amplio, razonamiento bajo (pensar gasta el mismo tope) y, si aun así el
        proveedor lo corta, `complete_long` le pide continuar y une los trozos. Si
        ni así se completa, se avisa dentro del propio texto."""
        ctx = (transcript or "").strip() or "(sin transcripción)"
        topic = self._course.topic if self._course is not None else ""
        stable, variable = self._material(topic or None)
        system = self._system(SYSTEM_PROMPT_SUMMARY, stable, rules=GROUNDING_SUMMARY)
        messages = [{"role": "user", "content": (
            f"{self._fragments(variable)}"
            f"Transcripción de la clase:\n\"\"\"\n{ctx}\n\"\"\"\n\n"
            f"Genera el repaso siguiendo el formato indicado.")}]
        kw = dict(deep=True, timeout=timeout, reasoning="low")
        try:
            text, truncated = self._llm.complete_long(
                system, messages, max_tokens=max_tokens, **kw)
        except AIError as e:
            # Un proveedor con tope de salida menor rechaza el max_tokens amplio (400):
            # se reintenta con uno conservador y más continuaciones.
            if e.status != 400 or "max" not in str(e).lower():
                raise
            text, truncated = self._llm.complete_long(
                system, messages, max_tokens=_MAX_SUMMARY_SAFE, max_continuations=4, **kw)
        return text + _SUMMARY_CUT_NOTICE if truncated else text

    # ── Generador de términos técnicos (afina la transcripción) ──────────────
    def generate_terms(self, topic, existing=None, max_tokens=600) -> list:
        """A partir del nombre del curso/tema, pide al LLM la terminología técnica probable.
        Devuelve una lista de términos limpios (para mostrarlos como chips editables).
        Sin razonamiento: los modelos que "piensan" consumían el presupuesto antes de
        escribir la lista y devolvían vacío sin error."""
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
            max_tokens=max_tokens, deep=False, reasoning=_LIVE, timeout=_LIVE_TIMEOUT)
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
