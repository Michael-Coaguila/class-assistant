"""Tests del corte forzado de enunciados largos (vad.quietest_cut): función pura,
no necesita cargar Silero."""

import numpy as np

from class_assistant.vad import VoiceSegmenter, is_silent_tail, quietest_cut

_SR = 16000


def _habla(seconds, seed=0):
    """Ruido con la energía de una voz normal (sirve de "habla continua")."""
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(int(seconds * _SR)) * 0.1).astype(np.float32)


def test_corta_en_la_pausa_de_los_ultimos_segundos():
    audio = _habla(14)
    pausa = slice(int(12.4 * _SR), int(12.6 * _SR))        # 200 ms de silencio a 12,5 s
    audio[pausa] = 0.0
    cut = quietest_cut(audio, _SR)
    assert pausa.start <= cut <= pausa.stop                 # dentro de la pausa


def test_ignora_las_pausas_anteriores_a_la_zona_de_busqueda():
    # Una pausa a los 5 s no sirve: cortar ahí devolvería 9 s al enunciado siguiente.
    audio = _habla(14)
    audio[int(5.0 * _SR):int(5.4 * _SR)] = 0.0
    assert quietest_cut(audio, _SR) >= len(audio) - 3 * _SR


def test_sin_pausa_clara_corta_igualmente_cerca_del_final():
    audio = _habla(14, seed=3)
    cut = quietest_cut(audio, _SR)
    assert len(audio) - 3 * _SR <= cut < len(audio)


def test_audio_mas_corto_que_la_zona_de_busqueda_se_corta_al_final():
    audio = _habla(2)
    assert quietest_cut(audio, _SR) == len(audio)


def test_lo_que_queda_tras_el_corte_es_corto():
    # El resto abre el enunciado siguiente: nunca debe acercarse a la duración máxima.
    audio = _habla(14, seed=5)
    audio[int(11.2 * _SR):int(11.35 * _SR)] = 0.0
    cut = quietest_cut(audio, _SR)
    assert 0 < len(audio) - cut <= 3 * _SR


# ── La cola de silencio tras un corte no se transcribe (Whisper inventaría texto) ──

def test_cola_de_silencio_tras_el_corte_se_descarta():
    fondo = _habla(1.0) * 0.1                    # ruido de fondo: 10 % del nivel de voz
    assert is_silent_tail(fondo, reference_rms=0.1, sample_rate=_SR) is True


def test_una_palabra_final_real_se_conserva():
    resto = np.concatenate([_habla(0.4), np.zeros(int(0.6 * _SR), dtype=np.float32)])
    assert is_silent_tail(resto, reference_rms=0.1, sample_rate=_SR) is False


def test_un_resto_largo_nunca_se_descarta_por_flojo():
    # Si el profesor siguió hablando bajito varios segundos, eso es habla.
    assert is_silent_tail(_habla(3.0) * 0.1, reference_rms=0.1, sample_rate=_SR) is False


# ── flush: el rescate pide transcribir YA el enunciado a medias ────────────────

def _segmentador(collecting, seconds):
    """VoiceSegmenter con estado puesto a mano (sin cargar Silero): `flush` solo
    mira lo recogido hasta el momento."""
    seg = VoiceSegmenter.__new__(VoiceSegmenter)
    audio = _habla(seconds)
    seg._sr = _SR
    seg._collecting = collecting
    seg._utter = [audio] if len(audio) else []
    seg._utter_len = len(audio)
    seg._cut_rms = None
    return seg


def test_flush_entrega_lo_recogido_y_sigue_escuchando():
    seg = _segmentador(collecting=True, seconds=3.0)
    audio = seg.flush()
    assert audio is not None and len(audio) == 3 * _SR
    assert seg._collecting is True and seg._utter_len == 0   # el resto será otro enunciado
    assert seg._cut_rms is not None      # la cola de silencio que quede se descartará
    assert seg.flush() is None           # ya no queda nada que entregar


def test_flush_sin_voz_en_curso_no_entrega_nada():
    assert _segmentador(collecting=False, seconds=3.0).flush() is None


def test_flush_ignora_un_instante_demasiado_corto():
    assert _segmentador(collecting=True, seconds=0.2).flush() is None
