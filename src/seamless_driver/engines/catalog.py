"""Motores, idiomas y voces que ofrece la app. Solo biblioteca estándar.

Lo usan la interfaz, el servicio, el instalador y el worker. Los archivos de
cada modelo (URL, revisión fija y SHA-256) están en ``models.json`` y solo los
lee el instalador para descargar; al funcionar, la app no se conecta a nada.
"""

from __future__ import annotations

import functools
import json
import os
from pathlib import Path
from typing import NamedTuple

from seamless_driver.paths import ROOT


class Language(NamedTuple):
    short: str  # código de Whisper, Parakeet y NeuTTS
    name: str  # en español
    english: str
    voice: str  # voz de Piper; vacío si solo la tiene NeuTTS


# Idiomas que cubren a la vez reconocimiento, traducción y voz.
LANGUAGE_INFO: dict[str, Language] = {
    "arb": Language("ar", "Árabe", "Arabic", "ar_JO-kareem-medium"),
    "ben": Language("bn", "Bengalí", "Bengali", "bn_BD-google-medium"),
    "bul": Language("bg", "Búlgaro", "Bulgarian", "bg_BG-dimitar-medium"),
    "cat": Language("ca", "Catalán", "Catalan", "ca_ES-upc_ona-medium"),
    "ces": Language("cs", "Checo", "Czech", "cs_CZ-jirka-medium"),
    "cmn": Language("zh", "Chino mandarín", "Mandarin Chinese", "zh_CN-huayan-medium"),
    "dan": Language("da", "Danés", "Danish", "da_DK-talesyntese-medium"),
    "deu": Language("de", "Alemán", "German", "de_DE-thorsten-medium"),
    "ell": Language("el", "Griego", "Greek", "el_GR-rapunzelina-medium"),
    "eng": Language("en", "Inglés", "English", "en_US-lessac-medium"),
    "est": Language("et", "Estonio", "Estonian", "et_EE-news-medium"),
    "eus": Language("eu", "Euskera", "Basque", "eu_ES-maider-medium"),
    "fin": Language("fi", "Finés", "Finnish", "fi_FI-harri-medium"),
    "fra": Language("fr", "Francés", "French", "fr_FR-siwis-medium"),
    "heb": Language("he", "Hebreo", "Hebrew", "he_IL-saspeech-medium"),
    "hin": Language("hi", "Hindi", "Hindi", "hi_IN-pratham-medium"),
    "hun": Language("hu", "Húngaro", "Hungarian", "hu_HU-anna-medium"),
    "ind": Language("id", "Indonesio", "Indonesian", "id_ID-news_tts-medium"),
    "ita": Language("it", "Italiano", "Italian", "it_IT-paola-medium"),
    "jpn": Language("ja", "Japonés", "Japanese", ""),
    "kor": Language("ko", "Coreano", "Korean", "ko_KR-kss-medium"),
    "lit": Language("lt", "Lituano", "Lithuanian", "lt_LT-reginute1-medium"),
    "lvs": Language("lv", "Letón", "Latvian", "lv_LV-aivars-medium"),
    "nld": Language("nl", "Neerlandés", "Dutch", "nl_NL-pim-medium"),
    "nor": Language("no", "Noruego", "Norwegian", "no_NO-talesyntese-medium"),
    "pes": Language("fa", "Persa", "Persian", "fa_IR-amir-medium"),
    "pol": Language("pl", "Polaco", "Polish", "pl_PL-gosia-medium"),
    "por": Language("pt", "Portugués", "Portuguese", "pt_BR-faber-medium"),
    "ron": Language("ro", "Rumano", "Romanian", "ro_RO-mihai-medium"),
    "rus": Language("ru", "Ruso", "Russian", "ru_RU-irina-medium"),
    "slk": Language("sk", "Eslovaco", "Slovak", "sk_SK-lili-medium"),
    "slv": Language("sl", "Esloveno", "Slovenian", "sl_SI-artur-medium"),
    "spa": Language("es", "Español", "Spanish", "es_ES-sharvard-medium"),
    "sqi": Language("sq", "Albanés", "Albanian", "sq_AL-edon-medium"),
    "swe": Language("sv", "Sueco", "Swedish", "sv_SE-nst-medium"),
    "tur": Language("tr", "Turco", "Turkish", "tr_TR-dfki-medium"),
    "ukr": Language("uk", "Ucraniano", "Ukrainian", "uk_UA-ukrainian_tts-medium"),
    "urd": Language("ur", "Urdu", "Urdu", "ur_PK-fasih-medium"),
}
_ALIASES = {info.short: code for code, info in LANGUAGE_INFO.items()} | {"ara": "arb", "nb": "nor"}
# Argos nombra el noruego «nb»; el resto coincide con el código corto.
_ARGOS = {"no": "nb"}

_PARAKEET = frozenset(
    "bg hr cs da nl en et fi fr de el hu it lv lt mt pl pt ro sk sl es sv ru uk".split())
_NEUTTS = frozenset("en fr de es pt it ko zh ja".split())
# TinyASR se publica en paquetes de pocos idiomas. El inglés está en dos: el de
# ``en-ru-uk`` se equivoca menos.
_TINYASR = {"en": "en-ru-uk", "ru": "en-ru-uk", "uk": "en-ru-uk", "es": "en-es-it-pt",
            "it": "en-es-it-pt", "pt": "en-es-it-pt", "fr": "fr-de", "de": "fr-de"}


class Engine(NamedTuple):
    name: str
    about: str


# Por capa, en el orden en que se muestran.
ENGINES: dict[str, dict[str, Engine]] = {
    "asr": {
        "parakeet": Engine("Parakeet v3", "25 idiomas europeos, y reconoce cuál hablas. El más rápido."),
        "whisper-turbo": Engine(
            "Whisper large-v3-turbo", "Casi cualquier idioma, y lee tu vocabulario. El más preciso y el más lento."),
        "tinyasr": Engine(
            "TinyASR (Telegram)", "8 idiomas europeos. Usa mucha menos memoria que Parakeet, pero se equivoca más."),
        "whisper-base": Engine("Whisper base", "Casi cualquier idioma. Ligero y menos preciso."),
        "hex": Engine("Hex", "Usa los modelos que ya tengas en la app Hex. Si falla, se usa otro motor instalado."),
    },
    "mt": {
        "opus": Engine("Opus-MT", "Solo español ↔ inglés."),
        "argos": Engine("Argos Translate", "Todos los idiomas instalados, pasando por el inglés."),
    },
    "tts": {
        "piper": Engine("Piper", "Una voz por idioma. Muy ligero."),
        "neutts": Engine("NeuTTS Mini", "9 idiomas, varias voces y puede imitar la tuya."),
    },
}
EXTERNAL = frozenset({"hex"})  # apps aparte: no las instala ni las sustituye esta
LAYERS = {"asr": "Reconocimiento de voz", "mt": "Traducción", "tts": "Voz"}

# Voces incluidas en NeuTTS Mini, con el idioma en el que se grabaron.
NEUTTS_VOICES = {
    "lucia": "es", "carmen": "es", "diego": "es", "amelia": "en", "oscar": "en",
    "camille": "fr", "chloe": "fr", "louis": "fr", "jonas": "de", "lena": "de", "felix": "de",
    "giulia": "it", "marco": "it", "rafael": "pt", "beatriz": "pt", "wei": "zh", "mei": "zh",
    "hao": "zh", "haruka": "ja", "kenji": "ja", "minji": "ko", "junho": "ko",
}


def language_code(value: object) -> str:
    """Código de tres letras de un idioma admitido, o cadena vacía."""
    code = str(value or "").strip().lower()
    return code if code in LANGUAGE_INFO else _ALIASES.get(code, "")


def short_code(value: object) -> str:
    code = language_code(value)
    return LANGUAGE_INFO[code].short if code else ""


@functools.cache
def components() -> dict[str, dict]:
    """Modelos descargables: ``{"argos/es_en": {...}, "piper/…": {...}}``."""
    return json.loads(Path(__file__).with_name("models.json").read_text(encoding="utf-8"))


def argos_route(source: str, target: str) -> list[str]:
    """Paquetes de Argos para un par: directo si existe; si no, por el inglés."""
    a, b = (_ARGOS.get(code, code) for code in (source, target))
    if f"argos/{a}_{b}" in components():
        return [f"argos/{a}_{b}"]
    return [f"argos/{a}_en", f"argos/en_{b}"]


def component_files(name: str) -> list[str]:
    """Archivos que deben existir para dar un modelo por instalado."""
    if name.startswith("argos/"):
        return [f"{name}/installed.json"]
    return [item["path"] for item in components()[name]["files"]
            if not item["path"].endswith((".MODEL_CARD", "README.md", "LICENSE"))]


def recognizer(engine: str, language: str) -> str:
    """Modelo de voz a texto de un motor para ese idioma; vacío si no lo admite."""
    if engine == "tinyasr":
        return f"tinyasr/{_TINYASR[language]}" if language in _TINYASR else ""
    return "" if engine == "parakeet" and language not in _PARAKEET else engine


def needed(layer: str, engine: str, source: str, target: str) -> list[str] | None:
    """Modelos que usa un motor para un par de códigos cortos; None si no lo admite."""
    if engine in EXTERNAL:
        return None
    if layer == "asr":
        name = recognizer(engine, source)
        return [name] if name else None
    if layer == "mt":
        if engine == "opus":
            return [f"opus/{source}-{target}"] if {source, target} == {"es", "en"} else None
        return argos_route(source, target)
    if engine == "neutts":
        if target not in _NEUTTS:
            return None
        return ["neutts", "neutts-ja"] if target == "ja" else ["neutts"]
    voice = LANGUAGE_INFO[language_code(target)].voice if language_code(target) else ""
    return [f"piper/{voice}"] if voice else None


def models_dir() -> Path:
    override = os.environ.get("SEAMLESS_DRIVER_MODELS")
    if override:
        return Path(override).expanduser()
    local = ROOT / "models"
    if local.is_dir():
        return local
    xdg = Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser()
    return xdg / "seamless-driver" / "models"


def installed(directory: Path | None = None) -> set[str]:
    root = directory or models_dir()
    return {name for name in components()
            if all((root / path).is_file() for path in component_files(name))}


def pick(layer: str, wanted: str, source: str, target: str, present: set[str]) -> str:
    """El motor elegido o, si no sirve para ese par, el primero instalado que sirva."""
    for engine in dict.fromkeys((wanted, *ENGINES[layer])):
        names = needed(layer, engine, source, target)
        if names and present.issuperset(names):
            return engine
    return ""


def ready_languages(present: set[str]) -> list[str]:
    """Idiomas que se pueden oír, traducir (con el inglés) y pronunciar."""
    ready = []
    for code, info in LANGUAGE_INFO.items():
        other = "es" if info.short == "en" else "en"
        translated = info.short == "en" or (
            pick("mt", "argos", info.short, other, present) and pick("mt", "argos", other, info.short, present))
        if translated and pick("asr", "parakeet", info.short, other, present) \
                and pick("tts", "piper", other, info.short, present):
            ready.append(code)
    return ready
