"""decision.py — Lógica de decisión pura del controller, sin Qt.

Extraída de controller.py (roadmap fase 2) para poder testearla directamente:
el controller conserva la orquestación de hilos y señales; aquí vive lo que se
decide con datos simples (cooldowns, dedupe, recorte de memoria conversacional).
"""

import time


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
