#!/usr/bin/env python3
"""Cliente del motor rápido local de Seamless Driver.

El daemon y la app usan solo la biblioteca estándar de Python. La inferencia
real (Whisper base + Opus-MT es↔en + Piper) vive en el entorno privado
``venv/`` que instala ``install.sh`` y se ejecuta en un subproceso persistente
(``local_worker.py``) para no recargar los modelos en cada turno.
"""

from __future__ import annotations

import base64
import atexit
import json
import os
import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from seamless_driver.paths import ROOT

BASE_DIR = Path(__file__).resolve().parent  # los workers están aquí

LANG_SHORT = {
    "spa": "es",
    "es": "es",
    "eng": "en",
    "en": "en",
}
PAIR_MODELS = {
    ("es", "en"): "es-en",
    ("en", "es"): "en-es",
}

REQUIRED_MODEL_FILES = (
    "whisper-base/config.json",
    "whisper-base/model.bin",
    "whisper-base/tokenizer.json",
    "whisper-base/vocabulary.txt",
    "en-es/ct2/model.bin",
    "en-es/ct2/config.json",
    "en-es/ct2/shared_vocabulary.json",
    "en-es/source.spm",
    "en-es/target.spm",
    "es-en/ct2/model.bin",
    "es-en/ct2/config.json",
    "es-en/ct2/shared_vocabulary.json",
    "es-en/source.spm",
    "es-en/target.spm",
    "es_ES-sharvard-medium.onnx",
    "es_ES-sharvard-medium.onnx.json",
    "en_US-lessac-medium.onnx",
    "en_US-lessac-medium.onnx.json",
)


class LocalPipelineError(RuntimeError):
    """Error del motor rápido local (no instalado, caído o sin soporte)."""


@dataclass
class LocalTurn:
    """Resultado de un turno traducido por el motor local."""

    audio: bytes
    audio_mime: str = "audio/wav"
    source_text: str = ""
    translated_text: str = ""
    latency_ms: int = 0
    pipeline: str = "local"


def normalize_language(code: str | None) -> str:
    return LANG_SHORT.get(str(code or "").strip().lower(), "")


def local_pair_supported(source_lang: str, target_lang: str) -> bool:
    source = normalize_language(source_lang)
    target = normalize_language(target_lang)
    return (source, target) in PAIR_MODELS


def local_pair_name(source_lang: str, target_lang: str) -> str | None:
    return PAIR_MODELS.get(
        (normalize_language(source_lang), normalize_language(target_lang))
    )


def models_dir() -> Path:
    override = os.environ.get("SEAMLESS_DRIVER_MODELS")
    if override:
        return Path(override).expanduser()
    local = ROOT / "models"
    if local.is_dir():
        return local
    xdg = Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser()
    return xdg / "seamless-driver" / "models"


def venv_python(env: Path) -> Path:
    """Intérprete de un entorno virtual en cualquier sistema."""
    return env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def python_bin() -> Path:
    override = os.environ.get("SEAMLESS_DRIVER_LOCAL_PYTHON_BIN")
    if override:
        return Path(override).expanduser()
    local = venv_python(ROOT / "venv")
    if local.is_file():
        return local
    xdg = Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser()
    return venv_python(xdg / "seamless-driver" / "venv")


def worker_script() -> Path:
    return BASE_DIR / "local_worker.py"


def status() -> dict[str, Any]:
    """Estado instalable del motor rápido local (sin cargar modelos)."""
    directory = models_dir()
    interpreter = python_bin()
    worker = worker_script()
    missing = [
        relative
        for relative in REQUIRED_MODEL_FILES
        if not (directory / relative).is_file()
    ]
    problems: list[str] = []
    if not worker.is_file():
        problems.append(f"falta {worker.name}")
    if not interpreter.is_file():
        problems.append("falta el entorno privado venv")
    if missing:
        problems.append(f"faltan {len(missing)} archivos de modelos")
    available = not problems
    if available:
        message = "Whisper base + Opus-MT es↔en + Piper están disponibles sin conexión."
    else:
        message = "; ".join(problems)
    return {
        "available": available,
        "message": message,
        "models_dir": str(directory),
        "python": str(interpreter),
        "pairs": ["spa->eng", "eng->spa"],
        "languages": ["es", "en"],
    }


class LocalPipeline:
    """Cliente serializado de un único ``local_worker.py`` persistente."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._buffer = b""
        # (proceso, cola, hilo): select() no sirve con tuberías en Windows.
        self._reader = None
        self._models_dir = models_dir()
        self._python_bin = python_bin()
        self._script = worker_script()

    def installation_status(self):
        return status()

    def _close_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._buffer = b""
        if proc is None:
            return
        try:
            if proc.poll() is None:
                try:
                    if proc.stdin is not None:
                        proc.stdin.write(b'{"cmd":"quit"}\n')
                        proc.stdin.flush()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
        finally:
            reader, self._reader = self._reader, None
            if reader is not None and reader[0] is proc:
                reader[2].join(timeout=1.0)  # antes de cerrar su descriptor
            for stream in (proc.stdin, proc.stdout):
                try:
                    if stream is not None:
                        stream.close()
                except OSError:
                    pass

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def matches_environment(self) -> bool:
        return (
            self._models_dir == models_dir()
            and self._python_bin == python_bin()
        )

    def _ensure_started_locked(self) -> subprocess.Popen[bytes]:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            return proc
        if proc is not None:
            self._close_locked()
        info = self.installation_status()
        if not info["available"]:
            raise LocalPipelineError(
                "El motor rápido local no está instalado: " + str(info["message"])
            )
        command = [
            str(self._python_bin),
            str(self._script),
            "--models",
            str(self._models_dir),
        ]
        try:
            proc = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=None,
                bufsize=-1,
                cwd=str(ROOT),
            )
        except OSError as exc:
            raise LocalPipelineError(
                f"No se pudo iniciar el motor rápido local: {exc}"
            ) from exc
        self._proc = proc
        self._buffer = b""
        return proc

    def _output_locked(self, proc: subprocess.Popen[bytes]) -> queue.Queue:
        """Cola con la salida del proceso, alimentada por un hilo lector."""
        if self._reader is None or self._reader[0] is not proc:
            chunks: queue.Queue = queue.Queue()
            descriptor = proc.stdout.fileno()

            def pump() -> None:
                while True:
                    try:
                        chunk = os.read(descriptor, 65536)
                    except OSError:
                        chunk = b""
                    chunks.put(chunk)
                    if not chunk:
                        return

            thread = threading.Thread(target=pump, name="seamless-local-read", daemon=True)
            thread.start()
            self._reader = (proc, chunks, thread)
        return self._reader[1]

    def _read_line_locked(
        self, proc: subprocess.Popen[bytes], timeout: float
    ) -> dict[str, Any]:
        if proc.stdout is None:
            raise LocalPipelineError("El motor rápido local no tiene salida estándar.")
        chunks = self._output_locked(proc)
        deadline = time.monotonic() + max(0.1, timeout)
        while True:
            newline = self._buffer.find(b"\n")
            if newline >= 0:
                raw = self._buffer[:newline]
                self._buffer = self._buffer[newline + 1 :]
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise LocalPipelineError(
                        "El motor rápido local devolvió una respuesta inválida."
                    ) from exc
                if not isinstance(payload, dict):
                    raise LocalPipelineError(
                        "El motor rápido local devolvió una respuesta inesperada."
                    )
                return payload
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._close_locked()
                raise LocalPipelineError(
                    "El motor rápido local tardó demasiado en responder."
                )
            try:
                chunk = chunks.get(timeout=remaining)
            except queue.Empty:
                self._close_locked()
                raise LocalPipelineError(
                    "El motor rápido local tardó demasiado en responder."
                ) from None
            if not chunk:
                code = proc.poll()
                self._close_locked()
                detail = f" (código {code})" if code is not None else ""
                raise LocalPipelineError(
                    "El motor rápido local terminó inesperadamente"
                    + detail
                    + ". Revisa la instalación de modelos y dependencias."
                )
            self._buffer += chunk

    def _request(self, payload: dict[str, Any], *, timeout: float, on_audio=None) -> dict[str, Any]:
        with self._lock:
            proc = self._ensure_started_locked()
            if proc.stdin is None:
                self._close_locked()
                raise LocalPipelineError("El motor rápido local no acepta peticiones.")
            try:
                proc.stdin.write(
                    json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
                )
                proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                self._close_locked()
                raise LocalPipelineError(
                    f"No se pudo enviar la petición al motor rápido local: {exc}"
                ) from exc
            try:
                deadline = time.monotonic() + timeout
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise LocalPipelineError("El motor local tardó demasiado en responder.")
                    response = self._read_line_locked(proc, remaining)
                    if response.get("event") != "audio":
                        break
                    if on_audio is None:
                        raise LocalPipelineError("Fragmento de audio inesperado.")
                    try:
                        chunk = base64.b64decode(response["audio_base64"], validate=True)
                    except (KeyError, ValueError) as exc:
                        raise LocalPipelineError("Fragmento de audio inválido.") from exc
                    on_audio(chunk)
            except BaseException:
                self._close_locked()
                raise
        if not response.get("ok"):
            error = response.get("error") or "error desconocido en el motor local"
            raise LocalPipelineError(str(error))
        return response

    def status(self, *, timeout: float = 15.0) -> dict[str, Any]:
        return self._request({"cmd": "ping"}, timeout=timeout)

    def warmup(self, *, timeout: float = 120.0) -> dict[str, Any]:
        return self._request({"cmd": "warmup"}, timeout=timeout)

    def translate_only(self, audio, *, source_lang, target_lang, timeout=120):
        return self._request({
            "cmd": "translate", "audio_base64": base64.b64encode(audio).decode("ascii"),
            "source_lang": source_lang, "target_lang": target_lang,
        }, timeout=timeout)

    def synthesize(self, text, *, target_lang, timeout=120):
        response = self._request({
            "cmd": "synthesize", "text": text, "target_lang": target_lang,
        }, timeout=timeout)
        try:
            audio = base64.b64decode(response["audio_base64"], validate=True)
        except (KeyError, ValueError) as exc:
            raise LocalPipelineError("Respuesta de síntesis inválida.") from exc
        if not audio:
            raise LocalPipelineError("La síntesis devolvió audio vacío.")
        return audio

    def converse(
        self,
        audio: bytes,
        *,
        source_lang: str,
        target_lang: str,
        filename: str = "turno.wav",
        timeout: float = 120.0,
        on_audio=None,
    ) -> LocalTurn:
        if not audio:
            raise LocalPipelineError("El audio está vacío.")
        if not local_pair_supported(source_lang, target_lang):
            raise LocalPipelineError(
                "El motor rápido local solo cubre español ↔ inglés; "
                "se usará SeamlessM4T si está disponible."
            )
        started = time.monotonic()
        chunks = []
        def emit(chunk):
            chunks.append(chunk)
            on_audio(chunk)
        response = self._request(
            {
                "cmd": "converse",
                "audio_base64": base64.b64encode(audio).decode("ascii"),
                "source_lang": normalize_language(source_lang),
                "target_lang": normalize_language(target_lang),
                "filename": filename,
                "stream": on_audio is not None,
            },
            timeout=timeout,
            on_audio=emit if on_audio is not None else None,
        )
        try:
            translated_audio = base64.b64decode(response.get("audio_base64") or "", validate=True)
        except Exception as exc:
            raise LocalPipelineError(
                "El motor rápido local devolvió audio inválido."
            ) from exc
        if not translated_audio and not chunks:
            raise LocalPipelineError("El motor rápido local devolvió audio vacío.")
        latency = response.get("latency_ms")
        if not isinstance(latency, int):
            latency = round((time.monotonic() - started) * 1000)
        return LocalTurn(
            audio=translated_audio,
            audio_mime=str(response.get("audio_mime") or "audio/wav"),
            source_text=str(response.get("source_text") or "").strip(),
            translated_text=str(response.get("translated_text") or "").strip(),
            latency_ms=latency,
            pipeline="local",
        )


_default_lock = threading.Lock()
_default_pipeline: LocalPipeline | None = None


def get_default_pipeline() -> LocalPipeline:
    global _default_pipeline
    with _default_lock:
        if _default_pipeline is None or not _default_pipeline.matches_environment():
            if _default_pipeline is not None:
                _default_pipeline.close()
            _default_pipeline = LocalPipeline()
        return _default_pipeline


def close_default_pipeline() -> None:
    global _default_pipeline
    with _default_lock:
        if _default_pipeline is not None:
            _default_pipeline.close()
            _default_pipeline = None


atexit.register(close_default_pipeline)
