"""Cliente de XTTS v2 en un entorno independiente del motor rápido."""
import atexit
import base64
import os
import threading
import wave
from pathlib import Path

from seamless_driver.paths import ROOT
from seamless_driver.engines.local import LocalPipeline, LocalPipelineError, venv_python


def app_dir():
    root = ROOT
    if venv_python(root / "venv-xtts").is_file():
        return root
    return Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser() / "seamless-driver"


def validate_reference(filename):
    path = Path(filename).expanduser()
    if not filename or not path.is_file():
        raise ValueError("Selecciona un archivo WAV con tu voz en Ajustes.")
    if path.stat().st_size > 20 * 1024 * 1024:
        raise ValueError("La referencia de voz supera 20 MiB.")
    try:
        with wave.open(str(path), "rb") as wav:
            duration = wav.getnframes() / wav.getframerate()
            if wav.getsampwidth() != 2 or wav.getnchannels() != 1 or wav.getcomptype() != "NONE":
                raise ValueError("Usa un WAV PCM de 16 bits, mono.")
            if not 3 <= duration <= 60:
                raise ValueError("La referencia debe durar entre 3 y 60 segundos.")
    except (wave.Error, EOFError) as exc:
        raise ValueError("El archivo no es un WAV PCM válido.") from exc
    return path.resolve()


def status(reference=""):
    root = app_dir()
    files = ("config.json", "model.pth", "vocab.json", "speakers_xtts.pth")
    installed = venv_python(root / "venv-xtts").is_file() and all(
        (root / "models/xtts-v2" / name).is_file() for name in files
    )
    message = "XTTS instalado; selecciona tu grabación WAV."
    ready = False
    if not installed:
        message = "XTTS no instalado. Ejecuta ./install.sh --with-xtts."
    elif reference:
        try:
            validate_reference(reference)
            ready = True
            message = "XTTS y referencia disponibles. El perfil se carga al usarlo."
        except (ValueError, OSError) as exc:
            message = str(exc)
    return {"available": installed, "ready": ready, "message": message}


class XttsPipeline(LocalPipeline):
    def __init__(self):
        super().__init__()
        root = app_dir()
        self._python_bin = venv_python(root / "venv-xtts")
        self._models_dir = root / "models/xtts-v2"
        self._script = Path(__file__).with_name("xtts_worker.py")

    def installation_status(self):
        return status()

    def synthesize_voice(self, text, *, language, reference, timeout=120, on_audio=None):
        try:
            reference = validate_reference(reference)
        except (ValueError, OSError) as exc:
            raise LocalPipelineError(str(exc)) from exc
        response = self._request({
            "cmd": "synthesize", "text": text, "language": language,
            "reference": str(reference), "stream": on_audio is not None,
        }, timeout=timeout, on_audio=on_audio)
        try:
            return base64.b64decode(response.get("audio_base64") or "", validate=True)
        except ValueError as exc:
            raise LocalPipelineError("XTTS devolvió audio inválido.") from exc


_lock = threading.Lock()
_engine = None


def get_pipeline():
    global _engine
    with _lock:
        if _engine is None:
            _engine = XttsPipeline()
        return _engine


def close():
    global _engine
    with _lock:
        if _engine is not None:
            _engine.close()
            _engine = None


atexit.register(close)
