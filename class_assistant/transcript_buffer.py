"""
transcript_buffer.py — Contexto rodante de la clase (versión MVP + ventana temporal).

Guarda las líneas finales de la transcripción con marca de tiempo y entrega el texto
reciente para anclar las respuestas del asistente. `recent_text` admite límite por
caracteres y/o por ventana temporal (p. ej. "últimos 30 s" para el rescate / modo focus).
"""

import time


class TranscriptBuffer:
    def __init__(self, max_chars=4000):
        self._lines = []   # lista de (timestamp, line)
        self._max_chars = max_chars

    def add_final(self, text: str, speaker: str = None):
        text = (text or "").strip()
        if not text:
            return
        # Etiquetar al hablante da contexto al LLM (sabe qué dijo el profe vs. el alumno)
        line = f"{speaker}: {text}" if speaker else text
        self._lines.append((time.time(), line))

    def recent_text(self, max_chars=None, seconds=None) -> str:
        """Texto reciente (más antiguo arriba). Si `seconds` se da, se limita a esa
        ventana temporal; si `max_chars` se da (o por defecto), se limita por caracteres.
        Si ambos, gana el más restrictivo."""
        cap = max_chars or self._max_chars
        cutoff = (time.time() - seconds) if seconds else None
        picked, total = [], 0
        for ts, line in reversed(self._lines):
            if cutoff is not None and ts < cutoff:
                break
            total += len(line) + 1
            picked.append(line)
            if total >= cap:
                break
        return "\n".join(reversed(picked))

    def recent_said_by(self, speaker: str, seconds: float) -> str:
        """Lo que dijo `speaker` en los últimos `seconds` (solo el texto, sin etiqueta)."""
        prefix = f"{speaker}: "
        cutoff = time.time() - seconds
        return "\n".join(line[len(prefix):] for t, line in self._lines
                         if t >= cutoff and line.startswith(prefix))

    def position(self) -> int:
        """Marca del punto actual de la transcripción (para `split_at`)."""
        return len(self._lines)

    def split_at(self, position: int, before_seconds: float = 45.0, max_chars=None):
        """Parte la transcripción en una marca de `position()` → (anterior, nuevo):
        `nuevo` = las líneas añadidas después de la marca; `anterior` = las de los
        `before_seconds` previos a lo nuevo (contexto). Para el modo focus, que analiza
        solo lo que aún no ha visto.

        Por posición y no por hora: el reloj de Windows avanza a saltos de ~15 ms, y
        una línea que llega en el mismo salto que la marca no puede distinguirse de
        las anteriores por su instante."""
        cap = max_chars or self._max_chars
        position = max(0, min(position, len(self._lines)))
        new = self._lines[position:]
        ref = new[0][0] if new else time.time()
        before = [line for t, line in self._lines[:position] if t >= ref - before_seconds]
        return "\n".join(before)[-cap:], "\n".join(line for _t, line in new)[-cap:]

    def clear(self):
        self._lines = []
