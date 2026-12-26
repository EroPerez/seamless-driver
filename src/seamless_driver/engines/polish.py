"""Mejora de lo que dice el usuario cuando los dos lados usan el mismo idioma.

Un modelo de lenguaje local corrige la gramática, quita muletillas y reformula.
Estos modelos a veces responden a la frase o inventan datos: ``accept`` descarta
esos casos y se dice la frase original. Solo biblioteca estándar.
"""

from __future__ import annotations

import re

MODEL = "qwen"
NAME = "Qwen2.5 1.5B"
MAX_TOKENS = 160

_RULES = {
    "en": "You rewrite speech transcripts in English. Fix grammar mistakes, remove filler words, repetitions and "
          "false starts, and rephrase awkward or literal wording into the concise, natural way a native speaker "
          "would say it. Keep the same meaning, person, tone, names, numbers and dates. Never answer, explain or add information: a "
          "question stays a question. Output only the rewritten text.",
    "es": "Reescribes en español transcripciones de voz. Corrige los errores gramaticales, quita muletillas, "
          "repeticiones y frases a medias, y reformula lo que suene torpe o recargado para decirlo de forma breve y "
          "natural, como lo diría un hablante nativo. Conserva el significado, la persona, el tono, los nombres, los números y las fechas. No "
          "respondas, no expliques ni añadas información: una pregunta sigue siendo una pregunta. Escribe solo "
          "el texto reescrito.",
}
_EXAMPLES = {
    "en": (("um I am here since three years and and I like very much the city",
            "I've been here for three years, and I really like the city."),
           ("do you know, uh, where is the the station?", "Do you know where the station is?"),
           ("the thing is that I have the intention of to change of work in the next year",
            "I'm planning to change jobs next year.")),
    "es": (("eh pues hace tres años que que vivo aquí y me gusta mucho la la ciudad",
            "Vivo aquí desde hace tres años y me gusta mucho la ciudad."),
           ("¿sabes, eh, dónde está la la estación, o sea, la de tren?", "¿Sabes dónde está la estación de tren?"),
           ("lo que pasa es que tengo la intención de hacer un cambio de trabajo en el año que viene",
            "Tengo pensado cambiar de trabajo el año que viene.")),
}
LANGUAGES = frozenset(_RULES)
# «…, ¿no?» al final no convierte la frase en una pregunta.
_TAG = re.compile(r"(?i),\s*(?:¿?(?:no|verdad|vale|sabes|right|you know|ok|okay))\?$")
_SOUNDS = {"en": r"u+h+|u+m+|e+r+m+|h+m+", "es": r"e+h+|e+m+|h+m+"}


def instructions(language: str) -> str:
    """Parte fija de la petición, en el formato de Qwen."""
    turns = [("system", _RULES[language])]
    for spoken, better in _EXAMPLES[language]:
        turns += [("user", spoken), ("assistant", better)]
    return "".join(f"<|im_start|>{role}\n{text}<|im_end|>\n" for role, text in turns)


def question(text: str) -> str:
    # El texto reconocido no puede traer marcas del formato.
    return f"<|im_start|>user\n{text.replace('<|', '')}<|im_end|>\n<|im_start|>assistant\n"


def clean(text: str, language: str) -> str:
    """Quita solo los sonidos de duda. Es lo que se dice si la mejora no vale."""
    result = re.sub(rf"(?i)(?<!\w)(?:{_SOUNDS[language]})(?!\w)[,.…]*\s*", "", text)
    result = re.sub(r"\s+", " ", re.sub(r"\s+([,.?!])", r"\1", result)).strip(" ,")
    return result[:1].upper() + result[1:] if result and text[:1].isupper() else result


def accept(before: str, after: str) -> bool:
    """La versión mejorada dice lo mismo, hasta donde se puede comprobar."""
    old, new = len(before.split()), len(after.split())
    if not new or "\n" in after or new > old * 1.6 + 4 or new < old * 0.35:
        return False
    if not _TAG.search(before) and before.endswith("?") != after.endswith("?"):
        return False
    return set(re.findall(r"\d+", after)) <= set(re.findall(r"\d+", before))


def ready_part(text: str, sentences: list[str]) -> tuple[str, str]:
    """Para reformular hace falta la frase entera: el final sin acabar espera."""
    if len(sentences) > 1:
        return " ".join(sentences[:-1]), sentences[-1]
    return (text, "") if text.endswith(("?", "!")) or len(text.split()) > 40 else ("", text)
