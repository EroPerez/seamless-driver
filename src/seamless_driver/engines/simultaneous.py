"""Decide qué se puede decir ya de una frase que todavía se está pronunciando.

El audio de la frase abierta se vuelve a reconocer cada pocas décimas. Una
palabra se da por buena cuando dos lecturas seguidas coinciden, y su traducción,
cuando coinciden dos traducciones seguidas. Lo que ya ha sonado no se corrige:
se impone como comienzo de la traducción siguiente. Solo biblioteca estándar.
"""

from __future__ import annotations

from typing import Any, Callable

SENTENCE_END = (".", "?", "!", "…")
MIN_SOURCE_WORDS = 3  # con menos contexto la traducción cambia demasiado
HOLD_WORDS = 2  # las últimas palabras traducidas son las que más cambian
MAX_SENTENCE_S = 15.0  # una frase sin puntuación no crece sin límite


def bare(word: str) -> str:
    """La palabra sin puntuación ni mayúsculas, que varían entre lecturas."""
    return "".join(letter for letter in word if letter.isalnum()).lower()


def agreement(before: list[str], now: list[str]) -> int:
    """Cuántas palabras del comienzo coinciden en las dos lecturas."""
    count = 0
    for old, new in zip(before, now):
        if bare(old) != bare(new):
            break
        count += 1
    return count


def words_with_times(tokens: list[str], starts: list[float]) -> tuple[list[str], list[float]]:
    """Agrupa los tokens del reconocedor en palabras, con el segundo en que empiezan."""
    words: list[str] = []
    times: list[float] = []
    boundary = True  # Parakeet da el espacio suelto delante de los números
    for token, start in zip(tokens, starts):
        text = token.replace("▁", " ")
        if not text.strip():
            boundary = True
        elif boundary or text.startswith(" "):
            words.append(text.strip())
            times.append(start)
            boundary = False
        else:
            words[-1] += text
    return words, times


def _sentence_end(words: list[str], stable: int, seconds: float, final: bool, covered: int) -> int | None:
    """Índice de la última palabra de la primera frase completa.

    Nunca cae dentro de las ``covered`` palabras ya traducidas en voz alta: se repetirían.
    """
    for index, word in enumerate(words[:stable]):
        # El reconocedor pone punto donde se acaba el audio: solo vale si hay más detrás.
        if word.endswith(SENTENCE_END) and covered <= index + 1 < stable:
            return index
    if final:
        return len(words) - 1
    if seconds >= MAX_SENTENCE_S and stable and stable >= covered:
        commas = [index for index, word in enumerate(words[:stable])
                  if index + 1 >= covered and word.endswith((",", ";", ":"))]
        return commas[-1] if commas else stable - 1
    return None


def advance(words: list[str], times: list[float], seconds: float, state: dict[str, Any] | None, *,
            final: bool, min_words: int, translate: Callable[[str, list[str]], list[str]],
            whole: bool = False) -> dict[str, Any]:
    """Un paso sobre el audio de la frase abierta.

    ``translate(texto, dicho)`` devuelve las palabras de la traducción, que debe
    empezar por ``dicho``. El resultado trae ``say`` (lo nuevo que se puede
    pronunciar), ``closed`` si la frase terminó, ``cut_s`` (audio ya consumido) y
    ``state`` para el paso siguiente. ``more`` avisa de que queda otra frase.
    Con ``whole`` no se dice nada hasta tener la frase completa.
    """
    state = state or {}
    spoken, before = list(state.get("spoken") or []), list(state.get("draft") or [])
    covered = int(state.get("covered") or 0)
    result: dict[str, Any] = {"source_text": " ".join(words), "translated_text": " ".join(spoken), "say": "",
                              "closed": final, "cut_s": seconds if final else 0.0, "more": False,
                              "state": {"heard": words, "spoken": spoken, "draft": before, "covered": covered}}
    if not words:
        return result
    stable = len(words) if final else agreement(state.get("heard") or [], words)
    end = _sentence_end(words, stable, seconds, final, covered)
    closing = end is not None
    ready = words[:end + 1] if closing else words[:stable]
    if not closing and (whole or len(ready) < MIN_SOURCE_WORDS):
        return result
    text = " ".join(ready)
    draft = translate(text if closing else text.rstrip(".?!…,;:"), spoken)
    limit = len(draft) if closing else min(agreement(before, draft), len(draft) - HOLD_WORDS)
    if limit > len(spoken) and (closing or limit - len(spoken) >= min_words):
        result["say"] = " ".join(draft[len(spoken):limit])
        spoken, covered = draft[:limit], len(ready)
    result.update(translated_text=" ".join(spoken), closed=closing)
    result["state"] = {"heard": words, "spoken": spoken, "draft": draft, "covered": covered}
    if closing:
        rest = words[end + 1:]
        result["source_text"] = text
        result["state"] = {"heard": rest, "spoken": [], "draft": []}
        if rest:
            result["cut_s"] = max(0.0, times[end + 1] - 0.08)
            result["more"] = final
        else:
            result["cut_s"] = seconds
    return result
