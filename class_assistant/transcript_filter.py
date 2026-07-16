"""
transcript_filter.py — Limpieza anti-alucinación de la salida del STT.

Whisper (local o nube) alucina sobre todo en silencio/ruido, con dos patrones típicos:
  · Bucles del decoder: repite una palabra o frase muchas veces seguidas
    ("universidad de la, universidad de la, universidad de la…").
  · Frases-artefacto memorizadas de subtítulos de YouTube ("suscríbete",
    "gracias por ver el video") que nadie dijo.

`clean_transcript(text)` colapsa las repeticiones y borra esas frases. Devuelve "" si,
tras limpiar, no queda nada con sentido (el enunciado era pura alucinación → se descarta).
Es determinista y no depende del proveedor, así que ayuda con CUALQUIER modelo Whisper.
"""

import re
import unicodedata

# Frases-artefacto (español + algo de inglés que Whisper suelta incluso en audio español).
_ARTIFACT_PATTERNS = [
    r"suscr[íi]bete(\s+al\s+canal)?",
    r"no\s+olvides\s+suscribirte",
    r"dale\s+(like|me\s+gusta)",
    r"comp[áa]rte(lo|\s+el\s+v[íi]deo)",
    r"comparte\s+el\s+v[íi]deo",
    r"en\s+el\s+(siguiente|pr[óo]ximo)\s+v[íi]deo",
    r"nos\s+vemos\s+en\s+el\s+pr[óo]ximo\s+v[íi]deo",
    r"hasta\s+el\s+pr[óo]ximo\s+v[íi]deo",
    r"gracias\s+por\s+ver(lo|\s+el\s+v[íi]deo)",   # con sufijo: "gracias por ver" suelto es habla legítima
    r"subt[íi]tulos\s+(realizados\s+)?por\b[^\n]{0,40}",   # acotado a 40 chars: no devorar la oración
    r"subtitulado\s+por\b[^\n]{0,40}",
    r"thank(s)?\s+you\s+for\s+watching",
    r"thanks\s+for\s+watching",
    r"(please\s+)?(don'?t\s+forget\s+to\s+)?(like\s+(and|&)\s+)?subscribe",
]
_ARTIFACT_RE = re.compile(
    r"(?i)\b(?:" + "|".join(_ARTIFACT_PATTERNS) + r")\b[\s.,!¡¿?…]*")

# Artefacto pegado al FINAL tras un cierre de frase (". Suscríbete al canal"): señal
# fuerte de saludo de cierre añadido, no de habla a media oración. Se quita conservando
# la puntuación previa. Es la ÚNICA escisión que hacemos (el resto es todo-o-nada).
_TRAILING_ARTIFACT_RE = re.compile(
    r"(?i)([.…!?])\s*(?:" + "|".join(_ARTIFACT_PATTERNS) + r")\b[\s.,!¡¿?…]*$")

_STRIP_CHARS = ".,;:!?¡¿\"'()[]…-"
_STOPWORDS = {"y", "e", "o", "u", "de", "la", "el", "los", "las", "a", "que", "un", "una"}


def _collapse_repeats(text, max_phrase=4):
    """Colapsa una palabra/frase (1–4 palabras) repetida en bucle a una sola copia.
    Una palabra suelta debe repetirse >=4 veces; una frase de varias palabras, >=3
    (3 repeticiones exactas de una frase ya son un bucle, no habla natural)."""
    words = text.split()
    n = len(words)
    if n < 2:
        return text
    norm = [w.lower().strip(_STRIP_CHARS) for w in words]
    out = []
    i = 0
    while i < n:
        collapsed = False
        max_p = min(max_phrase, (n - i) // 2)   # hace falta sitio para >=2 bloques
        for plen in range(max_p, 0, -1):
            reps, j = 1, i + plen
            while j + plen <= n and norm[j:j + plen] == norm[i:i + plen]:
                reps += 1
                j += plen
            if reps >= (4 if plen == 1 else 3):
                out.extend(words[i:i + plen])   # conservar UNA copia (texto original)
                i = j
                collapsed = True
                break
        if not collapsed:
            out.append(words[i])
            i += 1
    return " ".join(out)


def _strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s)
                   if not unicodedata.combining(c))


def _norm_words(s):
    # minúsculas + sin puntuación + SIN tildes: Whisper acentúa de forma inconsistente,
    # así que la comparación de eco debe ignorar diacríticos (analisis == análisis).
    out = []
    for w in (s or "").split():
        w = _strip_accents(w.strip(_STRIP_CHARS).lower())
        if w:
            out.append(w)
    return out


def clean_transcript(text, echo_phrases=None):
    if not text:
        return ""
    t = _collapse_repeats(text)
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return ""
    # 0) Eco del sesgo del STT: si el enunciado ES esencialmente el tema/curso/un término
    #    (el vocabulario que sembramos), no es habla real → descartar. Todo-o-nada: solo si
    #    las palabras del enunciado están CONTENIDAS en las de una frase-eco (o al revés),
    #    para no borrar una frase legítima que mencione un término de pasada.
    if echo_phrases:
        # Descartar SOLO si el enunciado ES esencialmente una frase-eco entera (el
        # tema/término dicho solo), comparando las palabras de CONTENIDO (sin conectores).
        # Igualdad, NO subconjunto: "Datos" NO se borra por ser parte de "Bases de datos",
        # y "el subnetting divide redes" (menciona el término) tampoco. Solo "Bases de
        # datos" dicho tal cual, o un término suelto ("TCP"), se descartan.
        utt = set(_norm_words(t)) - _STOPWORDS
        if utt and any(utt == (set(_norm_words(p)) - _STOPWORDS)
                       for p in echo_phrases if p):
            return ""
    # 1) Quitar un saludo de cierre pegado al final tras un punto (". Suscríbete al canal").
    t = _TRAILING_ARTIFACT_RE.sub(r"\1", t).strip()
    # 2) Decidir SOLO entre "descartar todo el enunciado" o "dejarlo intacto" — nunca
    #    recortamos a media frase. Quitamos los artefactos de una COPIA y miramos si queda
    #    contenido real (palabras que no sean conectores). Si no queda nada → el enunciado
    #    era puro artefacto/silencio → "". Si queda algo → un artefacto incrustado en habla
    #    legítima ("gracias por ver el ejemplo") y lo devolvemos SIN tocar.
    content = [w for w in (w.strip(_STRIP_CHARS).lower()
                           for w in _ARTIFACT_RE.sub(" ", t).split())
               if w and w not in _STOPWORDS]
    return "" if not content else t
