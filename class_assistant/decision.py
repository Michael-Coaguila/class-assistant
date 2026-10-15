"""decision.py — Lógica de decisión pura del controller, sin Qt.

Extraída de controller.py (roadmap fase 2) para poder testearla directamente:
el controller conserva la orquestación de hilos y señales; aquí vive lo que se
decide con datos simples (cooldowns, dedupe, recorte de memoria conversacional).
"""

import time

from class_assistant.retrieval import normalize_tokens

# Eco del profesor en el micrófono: proporción de las palabras con contenido del micro
# que también están en lo que el profesor acaba de decir, a partir de la cual se da por
# eco. La transcripción del eco nunca es idéntica (suena peor por el altavoz), de ahí
# que baste con la mitad.
_ECHO_MIN_SHARED = 0.5


def is_echo(mic_text: str, professor_text: str) -> bool:
    """¿Lo que captó el micrófono es el profesor sonando por los altavoces, y no el
    alumno? Solo se pregunta de enunciados del micro que coincidieron con audio de la
    clase. Se comparan palabras con contenido (sin tildes ni palabras vacías): el eco
    repite las del profesor; el alumno hablando encima dice otra cosa.

    Un enunciado con menos de dos palabras con contenido («sí, ya», «bien») se da por
    eco: con la clase sonando no hay forma de saber de quién es — puede ser un resto mal
    oído del profesor — y como «Tú: bien» no aporta nada al contexto."""
    mic = normalize_tokens(mic_text)
    if len(mic) < 2:
        return True
    professor = set(normalize_tokens(professor_text))
    shared = sum(1 for token in mic if token in professor)
    return shared / len(mic) >= _ECHO_MIN_SHARED


class CooldownGate:
    """Decide si un evento automático (sugerencia proactiva, análisis de focus)
    debe dispararse: nunca en paralelo con otro (busy), nunca antes de que venza
    el cooldown, y nunca dos veces seguidas por el mismo texto disparador.

    Solo consume estado (marca el cooldown y recuerda el disparador) cuando
    responde True: un intento rechazado no "gasta" el turno."""

    def __init__(self, cooldown_s: float, clock=time.time):
        self._cooldown_s = float(cooldown_s)
        self._clock = clock
        self._last_t = 0.0
        self._last_trigger = ""

    def should_fire(self, trigger: str, busy: bool = False) -> bool:
        if busy:
            return False
        if (self._clock() - self._last_t) < self._cooldown_s:
            return False
        if trigger == self._last_trigger:
            return False
        self._last_t = self._clock()
        self._last_trigger = trigger
        return True

    def remaining(self) -> float:
        """Segundos que faltan para que venza el cooldown (0 = ya se puede disparar)."""
        return max(0.0, self._cooldown_s - (self._clock() - self._last_t))

    def release(self):
        """Devuelve el turno: el último disparo no llegó a mostrar nada al usuario
        (el modelo contestó que no había nada que responder), así que no hay spam
        que evitar y la siguiente pregunta no debe esperar."""
        self._last_t = 0.0


class CandidateSlot:
    """Hueco de UN candidato proactivo en espera (la pregunta que llega mientras se
    responde otra, o durante el cooldown). Antes ese candidato se descartaba: si el
    profesor hacía dos preguntas seguidas, la segunda se perdía.

    Es un hueco y no una cola a propósito: en una clase en vivo solo interesa lo
    más reciente. Reglas: lo nuevo reemplaza a lo viejo, salvo que lo viejo sea una
    pregunta segura y lo nuevo solo una sospecha; y un candidato caduca (la clase
    ya siguió y la sugerencia llegaría tarde)."""

    _RANK = {"pregunta": 2, "concepto": 1, "dudoso": 0}

    def __init__(self, max_age_s: float, clock=time.time):
        self._max_age_s = float(max_age_s)
        self._clock = clock
        self._item: tuple | None = None   # (texto, tipo, instante)

    def offer(self, text: str, kind: str, at: float | None = None):
        """Propone un candidato. `at` = instante original (para reofrecer uno que
        volvió de la clasificación sin rejuvenecerlo)."""
        if (self._item is not None and self._RANK.get(self._item[1], 0) == 2
                and self._RANK.get(kind, 0) < 2 and self._fresh(self._item)):
            return
        self._item = (text, kind, self._clock() if at is None else at)

    def _fresh(self, item) -> bool:
        return (self._clock() - item[2]) <= self._max_age_s

    def peek(self):
        """El candidato vigente (texto, tipo, instante) o None. Limpia el caducado."""
        if self._item is not None and not self._fresh(self._item):
            self._item = None
        return self._item

    def take(self):
        item = self.peek()
        self._item = None
        return item

    def clear(self):
        self._item = None


def trim_history(history, max_turns: int, max_chars: int):
    """Recorta la memoria conversacional [(pregunta, respuesta)]: primero por
    turnos y después por caracteres, descartando siempre los más antiguos, pero
    conservando al menos el último turno (aunque exceda el tope). Lista nueva."""
    out = list(history)[-max_turns:]
    total = sum(len(q) + len(a) for q, a in out)
    while len(out) > 1 and total > max_chars:
        q, a = out.pop(0)
        total -= len(q) + len(a)
    return out
