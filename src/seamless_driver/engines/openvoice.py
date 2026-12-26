"""Clonación de voz con OpenVoice V2: rutas, idiomas y cliente. Solo biblioteca estándar.

OpenVoice y MeloTTS necesitan PyTorch y versiones que chocan con las de los
demás motores: viven en su propio entorno (``venv-openvoice/``) y en un proceso
aparte (``voice_cloner.py``), que se inicia la primera vez que se usa.
"""

from __future__ import annotations

import atexit
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from seamless_driver.engines import catalog
from seamless_driver.engines.local import (
    BASE_DIR, FILE_TIMEOUT, LocalPipeline, LocalPipelineError, python_bin, venv_python)

NAME = "OpenVoice V2"
MIN_SPEED, MAX_SPEED = 0.5, 2.0


class BaseVoice(NamedTuple):
    melo: str  # código del idioma en MeloTTS
    embedding: str  # timbre de su voz base en base_speakers/ses/


LANGUAGES = {
    "es": BaseVoice("ES", "es"), "en": BaseVoice("EN", "en-newest"), "fr": BaseVoice("FR", "fr"),
    "zh": BaseVoice("ZH", "zh"), "ja": BaseVoice("JP", "jp"),
}  # el coreano necesita una librería que no se puede instalar en Windows ni en Python 3.13


def language(value: object) -> str:
    """Código corto de un idioma que OpenVoice sabe hablar: acepta ES, es, spa, JP…"""
    raw = str(value or "").strip().lower()
    code = "ja" if raw == "jp" else catalog.short_code(raw)  # MeloTTS lo llama JP
    if code not in LANGUAGES:
        raise ValueError(f"OpenVoice no admite el idioma «{value}». Admitidos: {', '.join(LANGUAGES)}.")
    return code


@dataclass(frozen=True)
class OpenVoicePaths:
    """Dónde están los pesos. ``checkpoints`` es la carpeta ``checkpoints_v2``."""

    models: Path  # carpeta openvoice/ de los modelos
    checkpoints: Path

    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> "OpenVoicePaths":
        models = catalog.models_dir() / "openvoice"
        custom = cfg["openvoice_checkpoints"]
        return cls(models, Path(custom).expanduser() if custom else models / "checkpoints_v2")

    @property
    def converter_config(self) -> Path:
        return self.checkpoints / "converter" / "config.json"

    @property
    def converter_checkpoint(self) -> Path:
        return self.checkpoints / "converter" / "checkpoint.pth"

    def base_embedding(self, code: str) -> Path:
        return self.checkpoints / "base_speakers" / "ses" / f"{LANGUAGES[code].embedding}.pth"

    def melo(self, code: str) -> Path:
        return self.models / "melo" / code

    def missing(self, code: str) -> Path | None:
        """Primer archivo que falta para hablar ese idioma."""
        wanted = [self.converter_config, self.converter_checkpoint, self.base_embedding(code)]
        for name in ("openvoice", f"openvoice/{code}"):
            wanted += [self.models.parent / path for path in catalog.component_files(name)
                       if "/checkpoints_v2/" not in path]
        return next((path for path in wanted if not path.is_file()), None)


def openvoice_python() -> Path:
    override = os.environ.get("SEAMLESS_DRIVER_OPENVOICE_PYTHON_BIN")
    if override:
        return Path(override).expanduser()
    # Junto al entorno de los demás motores: <app>/venv y <app>/venv-openvoice.
    return venv_python(python_bin().parents[2] / "venv-openvoice")


def problem(cfg: dict[str, Any], code: str) -> str:
    """Por qué no se puede usar OpenVoice en ese idioma; vacío si se puede."""
    if not openvoice_python().is_file():
        return "OpenVoice no está instalado. Repite la instalación con --with-openvoice."
    lost = OpenVoicePaths.from_config(cfg).missing(code)
    if lost:
        return f"Falta un archivo de OpenVoice: {lost}. Repite la instalación con --with-openvoice."
    return ""


def ready_languages(cfg: dict[str, Any]) -> list[str]:
    """Idiomas instalados, con el código de tres letras de la app."""
    return [catalog.language_code(code) for code in LANGUAGES if not problem(cfg, code)]


class VoiceCloner(LocalPipeline):
    """Cliente de un único ``voice_cloner.py`` persistente."""

    def __init__(self, paths: OpenVoicePaths, voices: Path) -> None:
        super().__init__()
        self.paths = paths
        self.voices = voices
        self._python_bin = openvoice_python()
        self._script = BASE_DIR / "voice_cloner.py"

    def _problem(self) -> str:
        return "" if self._python_bin.is_file() else "OpenVoice no está instalado."

    def _arguments(self) -> list[str]:
        return ["--models", str(self.paths.models.resolve()), "--checkpoints", str(self.paths.checkpoints.resolve()),
                "--voices", str(self.voices.resolve())]

    def clone(self, text: str, *, reference: str, language: str, speed: float = 1.0,
              timeout: float = FILE_TIMEOUT) -> bytes:
        """WAV con ``text`` leído con el timbre de la grabación ``reference``."""
        path = Path(reference).expanduser()
        if not reference or not path.is_file():
            raise ValueError(f"No existe la grabación de referencia: {reference or 'elige una en Ajustes'}")
        return self._audio(self._request({
            "cmd": "clone", "text": text, "reference": str(path.resolve()), "language": language, "speed": speed,
        }, timeout=timeout))


_lock = threading.Lock()
_cloner: VoiceCloner | None = None


def get_cloner(cfg: dict[str, Any], voices: Path) -> VoiceCloner:
    """El proceso se conserva entre peticiones; solo cambia si cambian las rutas."""
    global _cloner
    paths = OpenVoicePaths.from_config(cfg)
    with _lock:
        if _cloner is None or (_cloner.paths, _cloner.voices, _cloner._python_bin) != (
                paths, voices, openvoice_python()):
            if _cloner is not None:
                _cloner.close()
            _cloner = VoiceCloner(paths, voices)
        return _cloner


def close_cloner() -> None:
    global _cloner
    with _lock:
        if _cloner is not None:
            _cloner.close()
            _cloner = None


atexit.register(close_cloner)


def clone(text: str, *, cfg: dict[str, Any], voices: Path, target: str = "", reference: str = "",
          speed: object = 1.0) -> bytes:
    """Lo que usan la API y la línea de comandos. ``ValueError`` si la petición no es válida."""
    if not text.strip():
        raise ValueError("escribe un texto para generar la voz")
    code = language(target or cfg["language_b"])
    try:
        pace = float(speed)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError("speed debe ser un número") from exc
    if not MIN_SPEED <= pace <= MAX_SPEED:
        raise ValueError(f"speed debe estar entre {MIN_SPEED} y {MAX_SPEED}")
    trouble = problem(cfg, code)
    if trouble:
        raise LocalPipelineError(trouble)
    return get_cloner(cfg, voices).clone(
        text, reference=reference or cfg["voice_reference"], language=code, speed=pace)
