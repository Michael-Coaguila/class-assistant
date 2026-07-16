"""
detector.py — Detecta momentos clave en la transcripción (Etapa 1: heurísticas baratas).

Se ejecuta sobre cada línea final de la transcripción. Devuelve:
  · "pregunta"  → el profesor parece estar preguntando algo
  · "concepto"  → el profesor introduce/define un concepto
  · None        → nada relevante

Es a propósito barato (sin LLM): el controlador solo dispara una respuesta proactiva
cuando esto devuelve algo, con anti-spam. La Etapa 2 (un clasificador con el modelo
rápido para los casos dudosos) es una mejora posterior.
"""


def _norm(text: str) -> str:
    return (text or "").lower().strip()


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
_ASK_PHRASES = (
    "alguien sabe", "alguien me dice", "alguien puede", "alguien recuerda",
    "qué opinan", "quién me dice", "díganme", "a ver quién", "cómo resolver",
    "cómo se resuelve", "qué pasaría", "me podrían decir", "qué creen",
)
_INTERROGATIVE_STARTS = (
    "qué", "cómo", "cuál", "por qué", "para qué", "quién", "cuándo", "dónde", "cuánto",
)
_CONCEPT_PHRASES = (
    "se llama", "se define", "se conoce como", "conocido como", "el concepto de",
    "lo que significa", "se denomina",
)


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
    # Pregunta por arrancar con un interrogativo
    if any(t.startswith(w + " ") for w in _INTERROGATIVE_STARTS):
        return "pregunta"
    # Concepto introducido/definido
    if any(p in t for p in _CONCEPT_PHRASES):
        return "concepto"
    return None
