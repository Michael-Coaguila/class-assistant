"""
detector.py — Detecta momentos clave en la transcripción (Etapa 1: heurísticas baratas).

Se ejecuta sobre cada línea final de la transcripción. Devuelve:
  · "pregunta"  → el profesor claramente pregunta (puntuación o frase de aula)
  · "concepto"  → el profesor introduce/define un concepto
  · "dudoso"    → PODRÍA ser pregunta (arranque interrogativo, coletilla "…verdad"),
                  pero sin señal fuerte: el controller lo confirma con el modelo
                  rápido (Etapa 2, assistant.classify_snippet) antes de sugerir
  · None        → nada relevante

Es a propósito barato (sin LLM): los casos seguros disparan directo a coste cero;
solo los dudosos pagan una llamada mínima (una palabra de salida) al modelo rápido.
"""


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
    "qué opinan", "quién me dice", "díganme", "a ver quién", "cómo resolver",
    "cómo se resuelve", "qué pasaría", "me podrían decir", "qué creen",
)
_INTERROGATIVE_STARTS: tuple[str, ...] = (
    "qué", "cómo", "cuál", "por qué", "para qué", "quién", "cuándo", "dónde", "cuánto",
)
_CONCEPT_PHRASES: tuple[str, ...] = (
    "se llama", "se define", "se conoce como", "conocido como", "el concepto de",
    "lo que significa", "se denomina",
)
# Coletillas de pregunta al final de la frase ("…verdad", "…cierto", "…o no"): Whisper
# pierde el "¿?" y estas quedan como único rastro. Señal débil → "dudoso".
_TAG_ENDINGS = (" verdad", " cierto", " o no")

# Las frases patrón se comparan contra texto NORMALIZADO (sin tildes): normalizarlas
# aquí una vez mantiene las constantes de arriba legibles con su ortografía real.
_ASK_PHRASES = tuple(_norm(p) for p in _ASK_PHRASES)
_INTERROGATIVE_STARTS = tuple(_norm(p) for p in _INTERROGATIVE_STARTS)
_CONCEPT_PHRASES = tuple(_norm(p) for p in _CONCEPT_PHRASES)


def classify_segment(text: str):
    t = _norm(text)
    if len(t) < 8:
        return None
    # Pregunta por puntuación (cuando Whisper sí la conserva)
    if "?" in text or "¿" in text:
        return "pregunta"
    # Pregunta por frases típicas de aula
    if any(p in t for p in _ASK_PHRASES):
        return "pregunta"
    # Concepto introducido/definido
    if any(p in t for p in _CONCEPT_PHRASES):
        return "concepto"
    # Señales DÉBILES de pregunta (sin puntuación ni frase de aula): arranque con
    # interrogativo o coletilla al final. Antes disparaban directo y generaban falsos
    # positivos ("cómo les decía…" no es una pregunta); ahora las confirma el LLM.
    if any(t.startswith(w + " ") for w in _INTERROGATIVE_STARTS):
        return "dudoso"
    if any(t.endswith(e) for e in _TAG_ENDINGS):
        return "dudoso"
    return None
