"""
detector.py — Detecta momentos clave en la transcripción (Etapa 1: heurísticas baratas).

Se ejecuta sobre cada línea final de la transcripción. Devuelve:
  · "pregunta"  → el profesor claramente pregunta (pregunta con contenido al final
                  del enunciado, o frase típica de aula)
  · "concepto"  → el profesor introduce/define un concepto
  · "dudoso"    → PODRÍA ser pregunta, pero sin señal fuerte (arranque interrogativo
                  sin signos, coletilla "…verdad", o una pregunta tras la que el
                  profesor siguió hablando): el controller lo confirma con el modelo
                  rápido (Etapa 2, assistant.classify_snippet) antes de sugerir
  · None        → nada relevante

Es a propósito barato (sin LLM): los casos seguros disparan directo a coste cero;
solo los dudosos pagan una llamada mínima (una palabra de salida) al modelo rápido.

Reparto de trabajo entre etapas: esta etapa busca RECALL (que no se escape una
pregunta real) y solo descarta lo evidente; la precisión la pone el modelo. Por eso
lo que aquí se filtra sin preguntar es únicamente lo que, medido sobre clases
reales, casi nunca es una pregunta: las muletillas ("¿no?", "¿ya?", "¿por qué?"
suelto) y la logística ("¿me escuchan?"). En 9 000 líneas de clase, un tercio de
las líneas con "?" eran solo eso — y cada una gastaba una sugerencia y bloqueaba
las siguientes durante el enfriamiento.
"""


import re
import unicodedata


def _norm(text: str) -> str:
    """Minúsculas, sin tildes: Whisper a veces omite las tildes ("cuanto vale…"),
    y las frases patrón deben matchear igual. Las constantes de abajo pasan por
    la misma normalización al cargar el módulo."""
    t = unicodedata.normalize("NFKD", (text or "").lower().strip())
    return "".join(c for c in t if not unicodedata.combining(c))


# ════════════════════════════════════════════════════════════════════════════
#  ★ TU APORTE (modo aprendizaje) — heurísticas de detección ★
#
#  Decide qué cuenta como "el profesor está preguntando" o "introdujo un concepto".
#  Tú conoces cómo hablan tus profesores; ajústalo a tu realidad. Pistas/retos:
#    · Whisper en español A MENUDO se come el "¿" inicial y no pone "?", así que no
#      te fíes solo de la puntuación: las FRASES típicas son más fiables.
#    · Demasiado sensible → sugerencias de más (molesto). Poco sensible → se pierden
#      preguntas. Ese umbral lo defines tú aquí.
#    · Puedes añadir muletillas de tus profes ("a ver", "díganme", "quién sabe…").
#
#  Abajo hay un punto de partida razonable. AJÚSTALO.
# ════════════════════════════════════════════════════════════════════════════
_ASK_PHRASES: tuple[str, ...] = (
    "alguien sabe", "alguien me dice", "alguien puede", "alguien recuerda",
    "alguien conoce", "alguien quiere", "alguno sabe", "quién sabe", "quién puede",
    "quién quiere", "qué opinan", "quién me dice", "díganme", "dígame", "cuéntenme",
    "explíquenme", "a ver quién", "cómo resolver", "cómo se resuelve", "qué pasaría",
    "me podrían decir", "me pueden decir", "me puede decir", "qué creen",
    "qué entienden por", "la pregunta es", "les pregunto", "te pregunto",
    "den un ejemplo", "denme un ejemplo", "dame un ejemplo",
)
_INTERROGATIVE_STARTS: tuple[str, ...] = (
    "qué", "cómo", "cuál", "cuáles", "por qué", "para qué", "quién", "quiénes",
    "cuándo", "dónde", "cuánto", "cuánta", "cuántos", "cuántas",
)
_CONCEPT_PHRASES: tuple[str, ...] = (
    "se llama", "se define", "se conoce como", "conocido como", "el concepto de",
    "lo que significa", "se denomina",
)
# Coletillas de pregunta al final de la frase ("…verdad", "…cierto", "…o no"): Whisper
# pierde el "¿?" y estas quedan como único rastro. Señal débil → "dudoso".
_TAG_ENDINGS = (" verdad", " cierto", " o no")
# Arranques de relleno que preceden a la pregunta real ("a ver, entonces, ¿cuál…").
# Se quitan antes de mirar si la frase arranca con un interrogativo.
_LEAD_INS: tuple[str, ...] = (
    "a ver", "entonces", "ahora", "bueno", "bien", "pero", "pues", "listo", "o sea",
    "ok", "okay", "ya", "y",
)
# Preguntas de LOGÍSTICA: llevan signos y varias palabras, pero no piden contenido.
_LOGISTICS: tuple[str, ...] = (
    "me escuchan", "me escucha", "me oyen", "se escucha", "se oye", "se ve mi pantalla",
    "se ve la pantalla", "ven mi pantalla", "están ahí", "estamos de acuerdo",
    "alguna pregunta", "alguna duda", "alguna consulta", "se entendió", "se entiende",
    "se va entendiendo", "me explico", "me dejo entender", "me siguen", "vamos bien",
    "de acuerdo", "quién va a exponer", "quién expone", "están listos", "estás listo",
    "todo bien", "qué tal",
)
# Muletillas que cierran una frase ("…con la empresa, no?"). Cuando Whisper se come
# el "¿", el tramo interrogativo abarca toda la frase y parecería una pregunta larga.
_TAG_WORDS: tuple[str, ...] = (
    "no", "verdad", "cierto", "ya", "eh", "sí", "ok", "vale", "listo", "correcto",
    "o no", "o sí",
)
# Una pregunta con signos y menos palabras que esto es una muletilla ("¿no?",
# "¿verdad?", "¿por qué?", "¿qué pasa?"): el profesor no espera respuesta.
_MIN_QUESTION_WORDS = 3
# Si tras la pregunta el profesor siguió hablando al menos esto, lo más probable es
# que se respondiera él mismo: deja de ser señal fuerte y decide el modelo.
_SELF_ANSWER_WORDS = 4

# Las frases patrón se comparan contra texto NORMALIZADO (sin tildes): normalizarlas
# aquí una vez mantiene las constantes de arriba legibles con su ortografía real.
_ASK_PHRASES = tuple(_norm(p) for p in _ASK_PHRASES)
_CONCEPT_PHRASES = tuple(_norm(p) for p in _CONCEPT_PHRASES)
_LOGISTICS = tuple(_norm(p) for p in _LOGISTICS)
_TAG_WORDS = tuple(_norm(p) for p in _TAG_WORDS)
# Los interrogativos TAL COMO SE ESCRIBEN (con tilde). Sin tilde, "que", "como",
# "cuando" o "donde" son casi siempre relativos o conjunciones ("para que quede
# claro", "ya que uno cuesta…"); con tilde, Whisper ya decidió que era pregunta.
_ACCENTED_STARTS = tuple(w for w in (
    "qué", "cómo", "cuál", "cuáles", "por qué", "para qué", "quién", "quiénes",
    "cuándo", "dónde", "cuánto", "cuánta", "cuántos", "cuántas"))
_INTERROGATIVE_STARTS = tuple(_norm(p) for p in _INTERROGATIVE_STARTS)

# Tramo interrogativo: "¿…?" o, si Whisper se comió el "¿", desde el corte de frase
# anterior hasta el "?".
_QUESTION_SPAN = re.compile(r"¿[^¿?]*\?|[^.!?¿…]*\?")
_SENTENCE_SPLIT = re.compile(r"[.!?…;]+\s+")


def _marked_question(text: str):
    """Evalúa las preguntas CON signos. Devuelve "pregunta"/"dudoso", o None si no
    hay ninguna con contenido (solo muletillas o logística)."""
    verdict = None
    for m in _QUESTION_SPAN.finditer(text):
        q = _norm(m.group().strip(" ¿?"))
        if len(q.split()) < _MIN_QUESTION_WORDS or any(p in q for p in _LOGISTICS):
            continue
        if not m.group().lstrip().startswith("¿") and q.rsplit(",", 1)[-1].strip() in _TAG_WORDS:
            continue   # "…con la empresa, no?": la pregunta es solo la muletilla
        # ¿Quedó como lo último del enunciado, o el profesor siguió hablando?
        trailing = len(text[m.end():].split())
        verdict = "dudoso" if trailing >= _SELF_ANSWER_WORDS else "pregunta"
    return verdict


def _starts_with_interrogative(sentence: str, starts) -> bool:
    """¿La frase arranca con uno de `starts`, tras quitar el relleno inicial?"""
    s = sentence.strip(" ,¿¡")
    stripped = True
    while stripped:                      # "a ver, entonces, cuál…" → "cuál…"
        stripped = False
        for lead in _LEAD_INS:
            if s.startswith(lead + " ") or s.startswith(lead + ","):
                s = s[len(lead):].strip(" ,¿¡")
                stripped = True
    return any(s.startswith(w + " ") for w in starts)


def _unmarked_question(text: str) -> bool:
    """Pregunta SIN signos: una frase del enunciado arranca con interrogativo. Al
    principio del enunciado vale cualquier grafía (Whisper omite tildes); en las
    frases siguientes solo la grafía con tilde, que es la que distingue «¿qué…?»
    del «que» relativo que abre media transcripción."""
    sentences = [x for x in _SENTENCE_SPLIT.split(text.lower().strip()) if x.strip()]
    if not sentences:
        return False
    if _starts_with_interrogative(_norm(sentences[0]), _INTERROGATIVE_STARTS):
        return True
    return any(_starts_with_interrogative(x, _ACCENTED_STARTS) for x in sentences[1:])


def classify_segment(text: str):
    t = _norm(text)
    if len(t) < 8:
        return None
    # Pregunta por puntuación (cuando Whisper sí la conserva), con contenido
    marked = _marked_question(text or "")
    if marked == "pregunta":
        return "pregunta"
    # Pregunta por frases típicas de aula
    if any(p in t for p in _ASK_PHRASES):
        return "pregunta"
    if marked:
        return marked
    # Concepto introducido/definido
    if any(p in t for p in _CONCEPT_PHRASES):
        return "concepto"
    # Señales DÉBILES de pregunta (sin puntuación ni frase de aula): una frase del
    # enunciado arranca con interrogativo, o coletilla al final. Antes disparaban
    # directo y generaban falsos positivos ("cómo les decía…" no es una pregunta);
    # ahora las confirma el LLM.
    if "?" not in t and _unmarked_question(text):
        return "dudoso"
    if any(t.endswith(e) for e in _TAG_ENDINGS):
        return "dudoso"
    return None
