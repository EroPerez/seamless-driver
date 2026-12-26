"""Configuración persistente de la app y textos de los subtítulos."""

from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from seamless_driver.engines.catalog import ENGINES, LANGUAGE_INFO, NEUTTS_VOICES, language_code

CONFIG_ENV = "SEAMLESS_DRIVER_CONFIG"

LANGUAGES = {code: info.english for code, info in LANGUAGE_INFO.items()}
LANG_NAMES_ES = {code: info.name for code, info in LANGUAGE_INFO.items()}

DEFAULT_CONFIG: dict[str, Any] = {
    "ui_language": "auto",
    "language_a": "spa",
    "language_b": "eng",
    "asr_engine": "parakeet",
    "hex_model": "",  # vacío: el elegido en Hex
    "mt_engine": "opus",
    "tts_engine": "piper",
    "voice_a": "",  # voces de NeuTTS Mini; vacío elige la del idioma
    "voice_b": "",
    "vocabulary": "",
    "subtitles": True,
    "vad_threshold": 0.018,
    "remote_vad_threshold": 0.012,
    "physical_mic": "",
    "physical_output": "",
    "overlap": "wait",
    "virtual_mic_device": "",
    "call_capture_device": "",
    "silence_ms": 700,
    "streaming": True,
    "simultaneous": False,
    "stream_chunk_ms": 4000,
    "stream_silence_ms": 400,
    "improve": False,
    "voice_clone": False,
    "voice_reference": "",
    "voice_transcript": "",
    "openvoice_checkpoints": "",  # carpeta checkpoints_v2; vacío usa la que descarga el instalador
    "min_utterance_ms": 350,
    "max_utterance_ms": 12000,
    "auto_turn": True,
    "input_device": "",
    "output_device": "",
}


def config_path() -> Path:
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "~/.config")
    return Path(xdg).expanduser() / "seamless-driver" / "config.json"


def _clean_lang(value: Any, field_name: str) -> str:
    code = language_code(value)
    if not code:
        raise ValueError(f"{field_name}: el idioma «{value}» no está entre los admitidos")
    return code


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "si", "sí", "on", "yes"):
            return True
        if lowered in ("0", "false", "no", "off", ""):
            return False
    raise ValueError("valor booleano inválido")


def _as_int(value: Any, name: str, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} debe ser un entero") from exc
    if not low <= number <= high:
        raise ValueError(f"{name} debe estar entre {low} y {high}")
    return number


def _as_float(value: Any, name: str, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} debe ser un número") from exc
    if not low <= number <= high:
        raise ValueError(f"{name} debe estar entre {low} y {high}")
    return round(number, 4)


def validate_config(raw: dict[str, Any]) -> dict[str, Any]:
    """Valida y normaliza una configuración completa (o parcial sobre defaults)."""
    merged = dict(DEFAULT_CONFIG)
    merged.update({k: v for k, v in raw.items() if k in DEFAULT_CONFIG})

    clean: dict[str, Any] = {
        "language_a": _clean_lang(merged["language_a"], "language_a"),
        "language_b": _clean_lang(merged["language_b"], "language_b"),
        "subtitles": _as_bool(merged["subtitles"]),
        "vad_threshold": _as_float(merged["vad_threshold"], "vad_threshold", 0.001, 0.5),
        "remote_vad_threshold": _as_float(
            merged["remote_vad_threshold"], "remote_vad_threshold", 0.001, 0.5
        ),
        "physical_mic": str(merged.get("physical_mic") or "").strip(),
        "physical_output": str(merged.get("physical_output") or "").strip(),
        "overlap": str(merged["overlap"]).strip().lower(),
        "virtual_mic_device": str(merged.get("virtual_mic_device") or "").strip(),
        "call_capture_device": str(merged.get("call_capture_device") or "").strip(),
        "silence_ms": _as_int(merged["silence_ms"], "silence_ms", 200, 5000),
        "streaming": _as_bool(merged["streaming"]),
        "simultaneous": _as_bool(merged["simultaneous"]),
        "stream_chunk_ms": _as_int(merged["stream_chunk_ms"], "stream_chunk_ms", 1500, 10000),
        "stream_silence_ms": _as_int(merged["stream_silence_ms"], "stream_silence_ms", 200, 1000),
        "improve": _as_bool(merged["improve"]),
        "voice_clone": _as_bool(merged["voice_clone"]),
        "voice_reference": str(merged.get("voice_reference") or "").strip(),
        "voice_transcript": " ".join(str(merged.get("voice_transcript") or "").split()),
        "openvoice_checkpoints": str(merged.get("openvoice_checkpoints") or "").strip(),
        "vocabulary": " ".join(str(merged.get("vocabulary") or "").split()),
        "hex_model": str(merged["hex_model"] or "").strip(),
        "min_utterance_ms": _as_int(merged["min_utterance_ms"], "min_utterance_ms", 100, 3000),
        "max_utterance_ms": _as_int(merged["max_utterance_ms"], "max_utterance_ms", 1000, 30000),
        "auto_turn": _as_bool(merged["auto_turn"]),
        "input_device": str(merged.get("input_device") or ""),
        "output_device": str(merged.get("output_device") or ""),
        "ui_language": str(merged["ui_language"]).strip().lower(),
    }
    if clean["ui_language"] not in ("auto", "es", "en"):
        raise ValueError("ui_language debe ser 'auto', 'es' o 'en'")
    if clean["overlap"] not in ("wait", "mix", "interrupt"):
        raise ValueError("overlap debe ser 'wait', 'mix' o 'interrupt'")
    for layer, engines in ENGINES.items():
        key = f"{layer}_engine"
        clean[key] = str(merged[key]).strip().lower()
        if clean[key] not in engines:
            raise ValueError(f"{key} debe ser uno de: {', '.join(engines)}")
    for key in ("voice_a", "voice_b"):
        clean[key] = str(merged[key] or "").strip().lower()
        if clean[key] and clean[key] not in NEUTTS_VOICES:
            raise ValueError(f"{key} debe estar vacío o ser una voz de NeuTTS Mini")
    if clean["min_utterance_ms"] > clean["max_utterance_ms"]:
        raise ValueError("min_utterance_ms no puede superar max_utterance_ms")
    return clean


CAPTION_GAP_S = 10.0


def clip_tail(text: str, limit: int) -> str:
    """Recorta por el principio: en un subtítulo interesa lo último."""
    if len(text) <= limit:
        return text
    tail = text[-limit:]
    return "… " + tail.split(" ", 1)[-1]


def caption_groups(turns: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Une los fragmentos seguidos de la misma persona en una sola frase."""
    groups: list[list[dict[str, Any]]] = []
    for turn in turns:
        if turn.get("status") == "cancelled" and not turn.get("translated_text"):
            continue
        last = groups[-1][-1] if groups else None
        if (last is not None and last.get("side") == turn.get("side")
                and float(turn.get("ts") or 0) - float(last.get("ts") or 0) <= CAPTION_GAP_S):
            groups[-1].append(turn)
        else:
            groups.append([turn])
    return groups


def caption_text(group: list[dict[str, Any]], key: str, limit: int) -> str:
    parts = (str(turn.get(key) or "").strip() for turn in group)
    return clip_tail(" ".join(part for part in parts if part), limit)


class ConfigStore:
    """Lee y guarda config.json de forma atómica."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config_path()
        self._config = self.load()

    def load(self) -> dict[str, Any]:
        raw: dict[str, Any] = {}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw = loaded
            except (OSError, json.JSONDecodeError):
                raw = {}
        try:
            return validate_config(raw)
        except ValueError:
            pass
        # Un valor inválido no debe borrar el resto de los ajustes.
        kept: dict[str, Any] = {}
        for key, value in raw.items():
            try:
                validate_config({**kept, key: value})
            except ValueError as exc:
                print(f"Aviso: se ignora {key} en {self.path}: {exc}", file=sys.stderr)
            else:
                kept[key] = value
        return validate_config(kept)

    def get(self) -> dict[str, Any]:
        return copy.deepcopy(self._config)

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ValueError("la configuración debe ser un objeto JSON")
        unknown = sorted(set(patch) - set(DEFAULT_CONFIG))
        if unknown:
            raise ValueError(f"claves desconocidas: {', '.join(unknown)}")
        merged = dict(self._config)
        merged.update(patch)
        clean = validate_config(merged)
        self._save(clean)
        self._config = clean
        return self.get()

    def _save(self, config: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=".seamless-config-", suffix=".json"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(config, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
