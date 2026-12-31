#!/usr/bin/env python3
"""Cliente de los motores locales de Seamless Driver.

El servicio y la app usan solo la biblioteca estándar de Python. La inferencia
vive en el entorno privado ``venv/`` que crea el instalador y se ejecuta en un
subproceso persistente (``local_worker.py``) para no recargar los modelos en
cada turno. Aquí se decide qué motor usa cada capa.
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
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from seamless_driver.engines import catalog, hex, polish
from seamless_driver.engines.catalog import ENGINES, LANGUAGE_INFO, LAYERS, models_dir
from seamless_driver.paths import ROOT

BASE_DIR = Path(__file__).resolve().parent  # el worker está aquí
TURN_TIMEOUT = 180.0
FILE_TIMEOUT = 900.0


class LocalPipelineError(RuntimeError):
    """Un motor local no está instalado, no admite el idioma o ha fallado."""


class NothingHeard(LocalPipelineError):
    """El audio no tiene palabras: un ruido, una respiración o un golpe."""

    def __init__(self) -> None:
        super().__init__("No se reconoció ninguna palabra.")


@dataclass
class LocalTurn:
    """Resultado de un turno traducido."""

    audio: bytes
    source_text: str = ""
    translated_text: str = ""
    latency_ms: int = 0
    engines: str = ""
    warnings: list[str] = field(default_factory=list)
    carry: str = ""  # texto reconocido que espera al siguiente fragmento


@dataclass
class LiveStep:
    """Avance de la traducción simultánea de una frase."""

    source_text: str = ""  # lo oído hasta ahora
    translated_text: str = ""  # lo ya pronunciado
    closed: bool = False  # la frase terminó
    more: bool = False  # tras cerrarla queda otra en el mismo audio
    cut_s: float = 0.0  # segundos de audio que ya no hacen falta
    state: dict[str, Any] | None = None
    engines: str = ""
    warnings: list[str] = field(default_factory=list)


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


_present: tuple[Path | None, float, set[str]] = (None, 0.0, set())


def present() -> set[str]:
    """Modelos instalados. El panel lo pide dos veces por segundo: se guarda un momento."""
    global _present
    directory = models_dir()
    if _present[0] != directory or time.monotonic() - _present[1] > 3:
        _present = (directory, time.monotonic(), catalog.installed(directory))
    return _present[2]


def ready_languages() -> list[str]:
    return catalog.ready_languages(present())


def installed_engines() -> list[str]:
    """Motores con algún modelo instalado."""
    names = {name.split("/")[0] for name in present()}
    if hex.available():
        names.add("hex")
    return [engine for layer in ENGINES.values() for engine in layer if engine in names]


def voice_for(cfg: dict[str, Any], language: str) -> str:
    """Voz elegida para el lado que oye ese idioma."""
    code = catalog.language_code(language)
    return cfg["voice_a"] if code == cfg["language_a"] else cfg["voice_b"] if code == cfg["language_b"] else ""


def _short(language: str) -> str:
    code = catalog.short_code(language)
    if not code:
        raise LocalPipelineError(f"El idioma «{language}» no está entre los admitidos.")
    return code


def plan(cfg: dict[str, Any], source: str, target: str, layers: tuple[str, ...] = tuple(LAYERS)) -> dict[str, str]:
    """Motor de cada capa para un par de idiomas, según los ajustes y lo instalado."""
    source, target = _short(source), _short(target)
    chosen = {"source": source, "target": target}
    for layer in layers:
        if layer == "mt" and source == target:
            continue
        engine = catalog.pick(layer, cfg[f"{layer}_engine"], source, target, present())
        if layer == "asr" and cfg["asr_engine"] == "hex" and hex.available():
            # El otro motor, si lo hay, cubre los fallos de Hex.
            chosen |= {"asr": "hex", "hex_model": cfg["hex_model"], "asr_fallback": engine}
            continue
        if not engine:
            codes = ",".join(dict.fromkeys(catalog.language_code(code) for code in (source, target)))
            names = " → ".join(LANGUAGE_INFO[code].name.lower() for code in codes.split(","))
            raise LocalPipelineError(
                f"Falta un modelo de {LAYERS[layer].lower()} para {names}. "
                f"Repite la instalación con --languages {codes}.")
        chosen[layer] = engine
    return chosen


def engine_names(chosen: dict[str, str]) -> str:
    names = [ENGINES[layer][chosen[layer]].name for layer in LAYERS if layer in chosen]
    return " · ".join([*names, polish.NAME] if chosen.get("improve") else names)


def improves(cfg: dict[str, Any], source: str, target: str) -> bool:
    """Se pide mejorar la frase: solo tiene sentido si no se va a traducir."""
    return bool(cfg["improve"]) and _short(source) == _short(target)


def improve_problem(source: str) -> str:
    """Por qué no se puede mejorar la frase en ese idioma; vacío si se puede."""
    if _short(source) not in polish.LANGUAGES:
        return "solo se puede en español e inglés."
    return "" if polish.MODEL in present() else "falta su modelo; repite la instalación para descargarlo."


def _live_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """En simultáneo, en lugar de Hex o TinyASR se usa Parakeet.

    Hex no da los tiempos de cada palabra, y el modo se ha probado solo con Parakeet.
    """
    return {**cfg, "asr_engine": "parakeet"} if cfg["asr_engine"] in ("hex", "tinyasr") else cfg


def simultaneous_ready(cfg: dict[str, Any], source: str, target: str) -> bool:
    """El modo simultáneo relee la frase sin parar: solo Parakeet es bastante rápido."""
    try:
        return plan(_live_config(cfg), source, target)["asr"] == "parakeet"
    except LocalPipelineError:
        return False


def clone_problem(cfg: dict[str, Any], target: str) -> str:
    """Por qué no se puede imitar la voz del usuario en ese idioma; vacío si se puede."""
    if not cfg["voice_reference"]:
        return "falta la grabación de referencia."
    try:
        validate_reference(cfg["voice_reference"])
    except ValueError as exc:
        return str(exc)
    if not cfg["voice_transcript"]:
        return "falta el texto exacto de la grabación."
    for code in (catalog.short_code(cfg["language_a"]), catalog.short_code(target)):
        names = catalog.needed("tts", "neutts", code, code)
        if not names:
            return f"NeuTTS Mini no admite este idioma: {code}"
        if not present().issuperset(names):
            return "NeuTTS Mini no está instalado; acepta sus condiciones en Hugging Face y repite la instalación."
    return ""


def clone_profile(cfg: dict[str, Any]) -> dict[str, str]:
    return {"path": cfg["voice_reference"], "transcript": cfg["voice_transcript"],
            "language": catalog.short_code(cfg["language_a"])}


def validate_reference(filename: str) -> Path:
    path = Path(filename).expanduser()
    if not filename or not path.is_file():
        raise ValueError("Selecciona un archivo WAV con tu voz en Ajustes.")
    try:
        with wave.open(str(path), "rb") as wav:
            duration = wav.getnframes() / wav.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError) as exc:
        raise ValueError("El archivo no es un WAV PCM válido.") from exc
    if not 3 <= duration <= 20:
        raise ValueError("La grabación debe durar entre 3 y 20 segundos (mejor, de 5 a 8).")
    return path.resolve()


def installation_problem() -> str:
    if not python_bin().is_file():
        return "Falta el entorno de los motores (venv). Repite la instalación."
    return ""


def status(cfg: dict[str, Any]) -> dict[str, Any]:
    """Qué hay instalado y qué motores se usarán en cada sentido, sin cargar modelos."""
    problem = installation_problem()
    active: dict[str, str] = {}
    if not problem:
        try:
            for side, pair in (("a", ("language_a", "language_b")), ("b", ("language_b", "language_a"))):
                chosen = plan(cfg, *(cfg[key] for key in pair))
                if side == "a" and cfg["voice_clone"] and not clone_problem(cfg, cfg["language_b"]):
                    chosen["tts"] = "neutts"
                active[side] = engine_names(chosen)
        except LocalPipelineError as exc:
            problem = str(exc)
    return {
        "available": not problem,
        "message": problem,
        "active": active,
        "voice": {"enabled": cfg["voice_clone"],
                  "problem": clone_problem(cfg, cfg["language_b"]) if cfg["voice_clone"] else ""},
        "installed": installed_engines(),
        "languages": ready_languages(),
        "models_dir": str(models_dir()),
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

    @property
    def pid(self) -> int | None:
        """Proceso de los motores, si está en marcha."""
        proc = self._proc
        return proc.pid if proc is not None and proc.poll() is None else None

    def matches_environment(self) -> bool:
        return (
            self._models_dir == models_dir()
            and self._python_bin == python_bin()
        )

    def _problem(self) -> str:
        return installation_problem()

    def _arguments(self) -> list[str]:
        return ["--models", str(self._models_dir)]

    def _ensure_started_locked(self) -> subprocess.Popen[bytes]:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            return proc
        if proc is not None:
            self._close_locked()
        problem = self._problem()
        if problem:
            raise LocalPipelineError(problem)
        command = [str(self._python_bin), str(self._script), *self._arguments()]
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
                f"No se pudo iniciar el motor local: {exc}"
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
            raise LocalPipelineError("El motor local no tiene salida estándar.")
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
                        "El motor local devolvió una respuesta inválida."
                    ) from exc
                if not isinstance(payload, dict):
                    raise LocalPipelineError(
                        "El motor local devolvió una respuesta inesperada."
                    )
                return payload
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._close_locked()
                raise LocalPipelineError(
                    "El motor local tardó demasiado en responder."
                )
            try:
                chunk = chunks.get(timeout=remaining)
            except queue.Empty:
                self._close_locked()
                raise LocalPipelineError(
                    "El motor local tardó demasiado en responder."
                ) from None
            if not chunk:
                code = proc.poll()
                self._close_locked()
                detail = f" (código {code})" if code is not None else ""
                raise LocalPipelineError(
                    "El motor local terminó inesperadamente"
                    + detail
                    + ". Revisa la instalación de modelos y dependencias."
                )
            self._buffer += chunk

    def _request(self, payload: dict[str, Any], *, timeout: float, on_audio=None) -> dict[str, Any]:
        with self._lock:
            proc = self._ensure_started_locked()
            if proc.stdin is None:
                self._close_locked()
                raise LocalPipelineError("El motor local no acepta peticiones.")
            try:
                proc.stdin.write(
                    json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
                )
                proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                self._close_locked()
                raise LocalPipelineError(
                    f"No se pudo enviar la petición al motor local: {exc}"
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

    def ping(self, *, timeout: float = 15.0) -> dict[str, Any]:
        return self._request({"cmd": "ping"}, timeout=timeout)

    def check(self, cfg: dict[str, Any]) -> None:
        """Lanza un error claro si falta algo para traducir en los dos sentidos."""
        info = status(cfg)
        if not info["available"]:
            raise LocalPipelineError(info["message"])

    def warmup(self, cfg: dict[str, Any], *, timeout: float = 300.0) -> None:
        for pair in (("language_a", "language_b"), ("language_b", "language_a")):
            source, target = (cfg[key] for key in pair)
            improve = improves(cfg, source, target) and not improve_problem(source)
            live = cfg["simultaneous"] and simultaneous_ready(cfg, source, target)
            chosen = plan(_live_config(cfg) if live else cfg, source, target)
            self._request({"cmd": "warmup", "improve": improve, "keep": cfg["simultaneous"], **chosen},
                          timeout=timeout)

    def transcribe(self, audio: bytes, *, language: str, cfg: dict[str, Any], timeout: float = FILE_TIMEOUT) -> str:
        return str(self._request({
            "cmd": "transcribe", "audio_base64": base64.b64encode(audio).decode("ascii"),
            "vocabulary": cfg["vocabulary"], **plan(cfg, language, language, ("asr",)),
        }, timeout=timeout).get("source_text") or "")

    def translate(self, text: str, *, source_lang: str, target_lang: str, cfg: dict[str, Any],
                  timeout: float = FILE_TIMEOUT) -> tuple[str, str]:
        """Devuelve la traducción y el motor usado."""
        chosen = plan(cfg, source_lang, target_lang, ("mt",))
        reply = self._request({"cmd": "translate", "text": text, **chosen}, timeout=timeout)
        return str(reply.get("translated_text") or ""), engine_names(chosen)

    def synthesize(self, text: str, *, language: str, cfg: dict[str, Any],
                   timeout: float = FILE_TIMEOUT) -> tuple[bytes, str]:
        """Devuelve el WAV y el motor usado."""
        chosen = plan(cfg, language, language, ("tts",))
        reply = self._request({"cmd": "synthesize", "text": text, "voice": voice_for(cfg, language), **chosen}, timeout=timeout)
        return self._audio(reply), engine_names(chosen)

    def voice_test(self, cfg: dict[str, Any], timeout: float = TURN_TIMEOUT) -> bytes:
        """Traduce el texto de la grabación y lo lee con la voz del usuario."""
        problem = clone_problem(cfg, cfg["language_b"])
        if problem:
            raise LocalPipelineError(f"No se puede usar tu voz: {problem}")
        text = cfg["voice_transcript"]
        if cfg["language_a"] != cfg["language_b"]:
            text = self.translate(text, source_lang=cfg["language_a"], target_lang=cfg["language_b"], cfg=cfg)[0]
        return self._audio(self._request({
            "cmd": "synthesize", "text": text, "tts": "neutts", "target": _short(cfg["language_b"]),
            "clone": clone_profile(cfg)}, timeout=timeout))

    @staticmethod
    def _audio(reply: dict[str, Any]) -> bytes:
        try:
            return base64.b64decode(reply.get("audio_base64") or "", validate=True)
        except ValueError as exc:
            raise LocalPipelineError("El motor local devolvió audio inválido.") from exc

    def _voiced(self, request: dict[str, Any], chosen: dict[str, str], *, cfg: dict[str, Any], source_lang: str,
                target_lang: str, clone: bool, improve: bool, on_audio, timeout: float) -> tuple[dict[str, Any], list[str], dict[str, str], bool]:
        """Envía una petición que acaba en voz, imitando la del usuario si se pide y se puede.

        Devuelve la respuesta, los avisos, los motores usados y si ya se entregó audio.
        """
        emitted = False

        def emit(chunk: bytes) -> None:
            nonlocal emitted
            emitted = True
            on_audio(chunk)

        warnings: list[str] = []
        if improve and improves(cfg, source_lang, target_lang):
            problem = improve_problem(source_lang)
            if problem:
                warnings.append(f"No se mejora lo que dices: {problem}")
            else:
                request, chosen = {**request, "improve": True}, {**chosen, "improve": True}
        profile = None
        if clone and cfg["voice_clone"]:
            problem = clone_problem(cfg, target_lang)
            if problem:
                warnings.append(f"No se usó tu voz: {problem}")
            else:
                profile = clone_profile(cfg)
        send = {"timeout": timeout, "on_audio": emit if on_audio is not None else None}
        if profile:
            try:
                reply = self._request({**request, "tts": "neutts", "clone": profile}, **send)
                return reply, warnings, {**chosen, "tts": "neutts"}, emitted
            except LocalPipelineError as exc:
                if emitted:
                    raise
                # Un fallo al imitar la voz no pierde el turno.
                warnings.append(f"No se pudo usar tu voz: {exc}")
        return self._request(request, **send), warnings, chosen, emitted

    def follow(self, audio: bytes, *, source_lang: str, target_lang: str, cfg: dict[str, Any],
               state: dict[str, Any] | None, final: bool, min_words: int, on_audio, clone: bool = False,
               improve: bool = False,
               speed: float = 1.0, timeout: float = TURN_TIMEOUT) -> LiveStep:
        """Traducción simultánea: ``audio`` es toda la frase abierta, que aún puede crecer."""
        chosen = plan(cfg, source_lang, target_lang)
        request = {"cmd": "follow", "audio_base64": base64.b64encode(audio).decode("ascii"),
                   "voice": voice_for(cfg, target_lang), "state": state, "final": final,
                   "min_words": min_words, "speed": speed, **chosen}
        reply, warnings, chosen, _emitted = self._voiced(
            request, chosen, cfg=cfg, source_lang=source_lang, target_lang=target_lang, clone=clone, improve=improve,
            on_audio=on_audio, timeout=timeout)
        return LiveStep(
            source_text=str(reply.get("source_text") or ""), translated_text=str(reply.get("translated_text") or ""),
            closed=bool(reply.get("closed")), more=bool(reply.get("more")), cut_s=float(reply.get("cut_s") or 0),
            state=reply.get("state"), engines=engine_names(chosen), warnings=warnings)

    def converse(self, audio: bytes, *, source_lang: str, target_lang: str, cfg: dict[str, Any],
                 clone: bool = False, on_audio=None, timeout: float = TURN_TIMEOUT,
                 prefix: str = "", partial: bool = False, speed: float = 1.0, improve: bool = False) -> LocalTurn:
        """Voz a voz: reconoce, traduce y pronuncia. ``clone`` imita la voz del usuario.

        ``improve`` corrige y reformula la frase si los dos idiomas son el mismo.

        Con ``partial`` la frase continúa en otro fragmento: solo se traduce lo que
        ya está completo y el resto vuelve en ``carry``, para pasarlo como ``prefix``.
        """
        if not audio and not prefix:
            raise LocalPipelineError("El audio está vacío.")
        chosen = plan(cfg, source_lang, target_lang)
        request = {
            "cmd": "converse", "audio_base64": base64.b64encode(audio).decode("ascii"),
            "vocabulary": cfg["vocabulary"], "voice": voice_for(cfg, target_lang),
            "stream": on_audio is not None, "prefix": prefix, "partial": partial, "speed": speed, **chosen,
        }
        started = time.monotonic()
        reply, warnings, chosen, emitted = self._voiced(
            request, chosen, cfg=cfg, source_lang=source_lang, target_lang=target_lang, clone=clone, improve=improve,
            on_audio=on_audio, timeout=timeout)
        if reply.get("asr"):  # Hex falló y se usó el otro motor
            chosen = {**chosen, "asr": str(reply["asr"])}
            warnings.append(f"No se pudo usar Hex: {reply.get('asr_problem') or ''}")
        if reply.get("source_text") == "" and not partial:
            raise NothingHeard()
        speech = self._audio(reply)
        if not speech and not emitted and reply.get("translated_text"):
            raise LocalPipelineError("El motor local devolvió audio vacío.")
        return LocalTurn(
            audio=speech,
            source_text=str(reply.get("source_text") or ""),
            translated_text=str(reply.get("translated_text") or ""),
            latency_ms=round((time.monotonic() - started) * 1000),
            engines=engine_names(chosen),
            warnings=warnings,
            carry=str(reply.get("carry") or ""),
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
