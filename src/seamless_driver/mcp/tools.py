"""Herramientas que ve el agente: consultar, grabar, medir y aplicar ajustes.

No devuelven lo que se dijo en las llamadas ni en las grabaciones del usuario:
el agente puede ser un servicio de Internet.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import statistics
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from seamless_driver.audio import capture
from seamless_driver.core.config import DEFAULT_CONFIG, ConfigStore, validate_config
from seamless_driver.engines import catalog, hex, local
from seamless_driver.engines.catalog import ENGINES
from seamless_driver.mcp import bench

INSTRUCTIONS = """Seamless Driver traduce llamadas de voz con motores locales. Estas herramientas sirven para \
encontrar los mejores ajustes para este equipo.

Cómo trabajar:
1. Llama a get_status y a get_call_stats. Pregunta al usuario qué prefiere (rapidez, precisión o poco procesador) si no lo ha dicho.
2. La voz de prueba es sintética y muy limpia. Para que la medida valga para su voz y su micrófono, propón grabar una \
muestra: enséñale el texto, espera a que esté listo y llama a record_sample.
3. Mide primero los ajustes actuales con measure. Después cambia una cosa cada vez, y no pruebes motores que no estén listos.
4. Repite la medida de las dos mejores combinaciones: entre dos medidas iguales puede haber unas décimas de diferencia.
5. Mide la ganadora con side="both", que es la carga de una conversación.
6. Enseña al usuario una tabla con lo medido y tu recomendación, y llama a apply_settings solo cuando la acepte.

Cómo leer las medidas: first_voice_s es la espera desde que se empieza a hablar hasta oír la traducción; end_lag_s, lo \
que tarda en acabar la traducción después de la voz; gaps_s, los silencios dentro de ella. cpu_pct por encima de 70 \
deja poco margen para la app de llamadas. recognition_error_pct no mide la calidad de la traducción: júzgala leyendo \
translated. Descarta una combinación si trae errors, o si engines no son los que querías medir."""

OPTIMIZE = """Encuentra los ajustes óptimos de Seamless Driver para este equipo, dando prioridad a: {priority}. \
Usa las herramientas de Seamless Driver y sigue sus instrucciones. Explícame los resultados en una tabla, en mi \
idioma, y pídeme permiso antes de grabar mi voz y antes de aplicar nada."""


def _engines(layer: str) -> dict[str, Any]:
    about = "; ".join(f"{key}: {engine.about}" for key, engine in ENGINES[layer].items())
    return {"type": "string", "enum": list(ENGINES[layer]), "description": about}


def _number(low: float, high: float, description: str) -> dict[str, Any]:
    return {"type": "integer" if isinstance(low, int) else "number", "minimum": low, "maximum": high,
            "description": description}


def _flag(description: str) -> dict[str, Any]:
    return {"type": "boolean", "description": description}


# Lo que el agente puede cambiar. Quedan fuera idiomas, dispositivos y rutas de archivos.
TUNABLE: dict[str, dict[str, Any]] = {
    "asr_engine": _engines("asr"),
    "hex_model": {"type": "string", "description": "Modelo de Hex; vacío usa el elegido en Hex."},
    "mt_engine": _engines("mt"),
    "tts_engine": _engines("tts"),
    "vocabulary": {"type": "string", "description": "Nombres y marcas para Whisper, separados por comas."},
    "streaming": _flag("Traduce por fragmentos, sin esperar al final de la intervención."),
    "simultaneous": _flag("Traduce mientras se habla. Va antes que streaming, necesita Parakeet y usa más procesador."),
    "stream_chunk_ms": _number(1500, 10000, "Con streaming: duración a partir de la cual se corta una frase larga."),
    "stream_silence_ms": _number(200, 1000, "Con streaming o simultaneous: pausa que cierra un fragmento."),
    "silence_ms": _number(200, 5000, "Sin streaming: silencio que cierra una intervención."),
    "min_utterance_ms": _number(100, 3000, "Voz mínima para no tomarla por un ruido."),
    "max_utterance_ms": _number(1000, 30000, "Duración máxima de una intervención."),
    "vad_threshold": _number(0.001, 0.5, "Nivel RMS a partir del cual se detecta la voz del usuario."),
    "remote_vad_threshold": _number(0.001, 0.5, "Lo mismo para la voz de la otra persona."),
    "overlap": {"type": "string", "enum": ["wait", "mix", "interrupt"],
                "description": "Qué pasa con la traducción remota si hablan a la vez. Es una preferencia: no se mide."},
    "voice_clone": _flag("Imita la voz del usuario. Es una preferencia: pregunta antes de cambiarla."),
    "improve": _flag("Con el mismo idioma en los dos lados, corrige lo que dice el usuario. Es una preferencia."),
}
_SETTINGS = {"type": "object", "properties": TUNABLE, "additionalProperties": False}
_READ = {"readOnlyHint": True, "openWorldHint": False}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_status", "title": "Ver equipo y ajustes",
        "description": "Equipo, idiomas, motores que se pueden usar, ajustes actuales y muestras de voz disponibles.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": _READ,
    },
    {
        "name": "get_call_stats", "title": "Ver tiempos de las llamadas",
        "description": "Retardos, avisos y errores de los últimos turnos reales de la llamada, por lado. "
                       "No incluye lo que se dijo.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": _READ,
    },
    {
        "name": "record_sample", "title": "Grabar una muestra de voz",
        "description": "Graba el micrófono del usuario mientras lee un texto en su idioma, para medir con su voz. Antes "
                       "de llamarla, enséñale el texto y espera a que diga que está listo. Devuelve el ruido, el nivel "
                       "de la voz y un umbral para empezar a probar. La grabación no sale del equipo y sustituye a la "
                       "anterior.",
        "inputSchema": {"type": "object", "additionalProperties": False, "required": ["text"], "properties": {
            "text": {"type": "string", "description": "Lo que va a leer, palabra por palabra. Dos o tres frases sin cifras."},
            "seconds": {"type": "integer", "minimum": 5, "maximum": 30, "default": 15,
                        "description": "Duración de la grabación."}}},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": "measure", "title": "Medir una combinación",
        "description": "Pasa una grabación por el puente real con los ajustes actuales más los cambios de settings, y "
                       "mide el retardo, los cortes, el error de reconocimiento y el procesador. No guarda nada ni "
                       "suena. Tarda lo que dura la grabación, más la carga de los motores.",
        "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
            "settings": {**_SETTINGS, "description": "Cambios que se prueban sobre los ajustes actuales."},
            "side": {"type": "string", "enum": ["a", "b", "both"], "default": "a",
                     "description": "a: habla el usuario; b: habla la otra persona; both: los dos a la vez."},
            "sample": {"type": "string", "enum": ["auto", "recording", "reference", "builtin"], "default": "auto",
                       "description": "Voz del lado a. recording: la de record_sample; reference: la grabación de "
                                      "referencia de Ajustes; builtin: voz sintética; auto: la primera que haya. "
                                      "El lado b siempre usa voz sintética."}}},
        "annotations": _READ,
    },
    {
        "name": "apply_settings", "title": "Aplicar ajustes",
        "description": "Guarda los cambios en la app. Úsala solo cuando el usuario los acepte. Devuelve undo, con los "
                       "valores anteriores, para deshacerlos con esta misma herramienta.",
        "inputSchema": {"type": "object", "additionalProperties": False, "required": ["settings"], "properties": {
            "settings": {**_SETTINGS, "minProperties": 1, "description": "Ajustes que se guardan."}}},
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
    },
]


class ToolError(RuntimeError):
    """Fallo que el agente puede entender y corregir."""


class Service:
    """El servicio de la app, si está en marcha. Tiene los ajustes en memoria: hay que cambiarlos en él."""

    def __init__(self, port: int | None = None) -> None:
        self.url = f"http://127.0.0.1:{port or os.environ.get('SEAMLESS_DRIVER_DAEMON_PORT', '8766')}"
        # Sin proxy: la petición no debe salir del equipo.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Respuesta del servicio, o None si no está en marcha."""
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.url + path, data=data, method=method,
                                         headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(request, timeout=10) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as exc:
            try:
                message = json.load(exc)["error"]
            except (ValueError, KeyError, TypeError):
                message = str(exc)
            raise ToolError(str(message)) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, ConnectionRefusedError):
                return None
            raise ToolError(f"El servicio de Seamless Driver no responde: {exc.reason}") from exc
        except (OSError, ValueError) as exc:
            raise ToolError(f"El servicio de Seamless Driver no responde: {exc}") from exc


class Toolbox:
    """Ejecuta las herramientas. Las llamadas llegan de una en una."""

    def __init__(self, store: ConfigStore | None = None, service: Service | None = None,
                 pipeline: local.LocalPipeline | None = None) -> None:
        self.store = store or ConfigStore()
        self.service = service or Service()
        # Proceso propio: medir no cambia los motores que tiene cargados la app.
        self.pipeline = pipeline or local.LocalPipeline()
        self._builtin: dict[str, bench.Sample] = {}
        folder = self.store.path.parent / "tuning"
        self._wav, self._text = folder / "sample.wav", folder / "sample.json"

    def close(self) -> None:
        self.pipeline.close()

    def call(self, name: str, arguments: dict[str, Any], *, cancel: threading.Event,
             progress: Callable[[str], None]) -> dict[str, Any]:
        schema = next(tool["inputSchema"] for tool in TOOLS if tool["name"] == name)
        unknown = sorted(set(arguments) - set(schema["properties"]))
        if unknown:
            raise ToolError(f"Argumentos desconocidos: {', '.join(unknown)}")
        try:
            if name == "get_status":
                return self.status()
            if name == "get_call_stats":
                return self.call_stats()
            if name == "record_sample":
                return self.record_sample(arguments, cancel, progress)
            if name == "measure":
                return self.measure(arguments, cancel, progress)
            return self.apply(arguments)
        except (bench.BenchError, local.LocalPipelineError, ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc
        except RuntimeError as exc:  # el puente no pudo arrancar
            raise exc if isinstance(exc, ToolError) else ToolError(str(exc)) from exc

    # -- estado ---------------------------------------------------------------

    def _state(self) -> dict[str, Any] | None:
        return self.service.request("GET", "/api/state")

    def _config(self, state: dict[str, Any] | None) -> dict[str, Any]:
        return validate_config(state["config"] if state else self.store.load())

    def _idle_config(self) -> dict[str, Any]:
        """Ajustes actuales, si no hay una llamada que estropear."""
        state = self._state()
        if state and state["bridge"]["running"]:
            raise ToolError("El puente está en marcha. Medir o grabar ahora estropearía la llamada y el resultado: "
                            "pide al usuario que lo detenga y repite.")
        return self._config(state)

    def status(self) -> dict[str, Any]:
        state = self._state()
        cfg = self._config(state)
        a, b = (catalog.short_code(cfg[key]) for key in ("language_a", "language_b"))
        present = local.present()

        def availability(layer: str, engine: str) -> str:
            if engine in catalog.EXTERNAL:
                return "listo" if hex.available() else "no instalado"
            if layer == "mt" and a == b:
                return "no hace falta: es el mismo idioma"
            needs = [catalog.needed(layer, engine, *pair) for pair in ((a, b), (b, a))]
            if None in needs:
                return "no admite estos idiomas"
            return "listo" if all(present.issuperset(names) for names in needs) else "no instalado"

        info = local.status(cfg)
        result = {
            "computer": {"system": platform.system(), "cores": os.cpu_count(), "memory_gb": _memory_gb()},
            "languages": {"a_user": cfg["language_a"], "b_remote": cfg["language_b"]},
            "app_running": state is not None,
            "bridge_running": bool(state and state["bridge"]["running"]),
            "engines": {layer: {engine: availability(layer, engine) for engine in options}
                        for layer, options in ENGINES.items()},
            "engines_in_use": info["active"],
            "problem": info["message"],
            "voice_clone_problem": local.clone_problem(cfg, cfg["language_b"]),
            "settings": {key: cfg[key] for key in TUNABLE},
            "defaults": {key: DEFAULT_CONFIG[key] for key in TUNABLE},
            "samples": [name for name in ("recording", "reference", "builtin") if self._has(name, cfg)],
            "suggested_text": bench.PHRASES.get(cfg["language_a"], ""),
        }
        if hex.available():
            try:
                result["hex_models"] = hex.models()
            except hex.HexError as exc:
                result["hex_problem"] = str(exc)
        return result

    def call_stats(self) -> dict[str, Any]:
        state = self._state()
        if state is None:
            raise ToolError("La app no está abierta, así que no hay turnos que consultar. Puedes usar measure.")
        sides = {}
        for side in ("a", "b"):
            turns = [turn for turn in state["bridge"]["turns"] if turn["side"] == side]
            sides[side] = {
                "turns": len(turns),
                "failed": sum(turn["status"] == "error" for turn in turns),
                # Por fragmentos se cuenta desde que se cierra el fragmento; en simultáneo, desde que se empieza a hablar.
                "first_voice_after_fragment_ms": _spread([turn.get("first_audio_queued_ms") for turn in turns]),
                "latency_ms": _spread([turn["latency_ms"] for turn in turns]),
                "engines": sorted({turn["pipeline"] for turn in turns if turn["pipeline"]}),
                "warnings": sorted({warning for turn in turns for warning in turn["warnings"]}),
                "errors": sorted({turn["error"] for turn in turns if turn["error"]}),
            }
        return {"sides": sides, "simultaneous": state["config"]["simultaneous"]}

    # -- muestras -------------------------------------------------------------

    def _recorded_text(self, cfg: dict[str, Any]) -> str:
        """Texto de la muestra grabada, si es del idioma actual."""
        try:
            saved = json.loads(self._text.read_text(encoding="utf-8"))
            return saved["text"] if saved["language"] == cfg["language_a"] and self._wav.is_file() else ""
        except (OSError, ValueError, KeyError, TypeError):
            return ""

    def _has(self, name: str, cfg: dict[str, Any]) -> bool:
        if name == "recording":
            return bool(self._recorded_text(cfg))
        if name == "reference":
            return bool(cfg["voice_transcript"]) and Path(cfg["voice_reference"] or "-").expanduser().is_file()
        return True

    def _sample(self, name: str, cfg: dict[str, Any], language: str) -> bench.Sample:
        if name == "recording":
            return bench.Sample(self._wav.read_bytes(), self._recorded_text(cfg))
        if name == "reference":
            path = local.validate_reference(cfg["voice_reference"])
            return bench.Sample(bench.to_16k(path.read_bytes()), cfg["voice_transcript"])
        if language not in self._builtin:
            self._builtin[language] = bench.builtin_sample(self.pipeline, cfg, language)
        return self._builtin[language]

    def record_sample(self, arguments: dict[str, Any], cancel: threading.Event,
                      progress: Callable[[str], None]) -> dict[str, Any]:
        text = " ".join(str(arguments.get("text") or "").split())
        if not text:
            raise ToolError("Falta el texto que va a leer el usuario.")
        seconds = arguments.get("seconds", 15)
        if isinstance(seconds, bool) or not isinstance(seconds, int) or not 5 <= seconds <= 30:
            raise ToolError("seconds debe ser un entero entre 5 y 30.")
        cfg = self._idle_config()
        if capture.LINUX and shutil.which("parec") is None:
            raise ToolError("No se encontró 'parec'; instala pulseaudio-utils.")
        progress("Grabando")
        audio = bench.record(cfg["physical_mic"] or "@DEFAULT_SOURCE@", seconds, cancel)
        levels = bench.microphone_levels(audio)
        if not levels["clear_speech"]:
            return {**levels, "saved": False,
                    "message": "La voz no se distingue del ruido. Revisa el micrófono, acércate a él y repite."}
        self._wav.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Primero se quita el texto: si algo falla, no queda uno que no corresponde al audio.
        self._text.unlink(missing_ok=True)
        self._wav.write_bytes(audio)
        self._text.write_text(json.dumps({"text": text, "language": cfg["language_a"]}, ensure_ascii=False),
                              encoding="utf-8")
        return {**levels, "saved": True, "current_vad_threshold": cfg["vad_threshold"]}

    # -- medir y aplicar ------------------------------------------------------

    @staticmethod
    def _patch(arguments: dict[str, Any], cfg: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """Cambios pedidos y ajustes completos con ellos."""
        patch = arguments.get("settings") or {}
        if not isinstance(patch, dict):
            raise ToolError("settings debe ser un objeto con los ajustes.")
        unknown = sorted(set(patch) - set(TUNABLE))
        if unknown:
            raise ToolError(f"Estos ajustes no se pueden cambiar desde aquí: {', '.join(unknown)}")
        full = validate_config({**cfg, **patch})
        return {key: full[key] for key in patch}, full

    def measure(self, arguments: dict[str, Any], cancel: threading.Event,
                progress: Callable[[str], None]) -> dict[str, Any]:
        side, wanted = arguments.get("side", "a"), arguments.get("sample", "auto")
        if side not in ("a", "b", "both"):
            raise ToolError("side debe ser 'a', 'b' o 'both'.")
        if wanted not in ("auto", "recording", "reference", "builtin"):
            raise ToolError("sample debe ser 'auto', 'recording', 'reference' o 'builtin'.")
        current = self._idle_config()
        patch, cfg = self._patch(arguments, current)
        self.pipeline.check(cfg)
        names = {}
        if side != "b":
            names["a"] = next(name for name in ("recording", "reference", "builtin") if self._has(name, cfg)) \
                if wanted == "auto" else wanted
            if not self._has(names["a"], cfg):
                raise ToolError(f"No hay ninguna muestra «{wanted}» en el idioma del usuario.")
        if side != "a":
            names["b"] = "builtin"
        progress("Preparando la voz de prueba")
        samples = {key: self._sample(name, cfg, cfg["language_a" if key == "a" else "language_b"])
                   for key, name in names.items()}
        result = bench.measure(self.pipeline, cfg, samples, cancel=cancel, progress=progress)
        for key, name in names.items():
            result["sides"][key]["sample"] = name
            if name != "builtin":  # lo que dijo el usuario no se entrega al agente
                del result["sides"][key]["heard"], result["sides"][key]["translated"]
        return {"changes": patch, **result}

    def apply(self, arguments: dict[str, Any]) -> dict[str, Any]:
        state = self._state()
        before = self._config(state)
        patch, full = self._patch(arguments, before)
        if not patch:
            raise ToolError("Falta indicar algún ajuste.")
        self.pipeline.check(full)
        if state is None:
            self.store = ConfigStore(self.store.path)
            after = self.store.update(patch)
        else:
            after = self.service.request("PUT", "/api/config", patch)
            if after is None:
                raise ToolError("La app se cerró antes de guardar. Repite la llamada.")
            after = after["config"]
        return {"applied": {key: after[key] for key in patch}, "undo": {key: before[key] for key in patch},
                "restart_bridge": bool(state and state["bridge"]["running"])}


def _memory_gb() -> float | None:
    try:
        return round(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 1e9, 1)
    except (AttributeError, ValueError, OSError):  # Windows
        return None


def _spread(values: list[Any]) -> dict[str, Any] | None:
    numbers = [value for value in values if value is not None]
    return {"median": round(statistics.median(numbers)), "max": max(numbers), "count": len(numbers)} if numbers else None
