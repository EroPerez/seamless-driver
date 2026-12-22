#!/usr/bin/env python3
"""Dispositivos de audio virtuales de Seamless Driver sobre PipeWire/PulseAudio.

Crea, mediante ``pactl``, dos destinos nulos y una fuente remapeada:

* ``Seamless-Driver-Mic``: micrófono virtual que la app de llamadas usa como
  entrada. El puente reproduce en su sink interno el audio traducido.
* ``Seamless-Driver-Call``: salida virtual que la app de llamadas usa como
  altavoz. El puente captura su monitor para traducir la voz remota.

Los módulos se cargan de forma dinámica (sin reiniciar PipeWire) y se pueden
volver a cargar si el servidor de audio se reinicia.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
from typing import Any

MIC_SINK = "seamless_driver_mic_sink"
MIC_SOURCE = "seamless_driver_mic"
CALL_SINK = "seamless_driver_call"

# PipeWire separa los argumentos de módulo por espacios ASCII; se usa un
# espacio duro (NBSP) para que el nombre visible sea "Seamless Driver …"
# sin partir el valor de device.description.
_NBSP = "\u00a0"
VISIBLE_MIC_DESCRIPTION = "Seamless Driver Mic"
VISIBLE_CALL_DESCRIPTION = "Seamless Driver Call"
MIC_SINK_DESCRIPTION = f"Seamless{_NBSP}Driver{_NBSP}Mic{_NBSP}Feed"
MIC_DESCRIPTION = f"Seamless{_NBSP}Driver{_NBSP}Mic"
CALL_DESCRIPTION = f"Seamless{_NBSP}Driver{_NBSP}Call"

_OUR_MODULES = {
    "module-null-sink": ("sink_name", (CALL_SINK, MIC_SINK)),
    "module-remap-source": ("source_name", (MIC_SOURCE,)),
}


class VirtualAudioError(RuntimeError):
    """Error al hablar con PipeWire/PulseAudio mediante pactl."""


def _clean_env() -> dict[str, str]:
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    env["LANGUAGE"] = "C"
    return env


class VirtualAudioManager:
    """Gestiona los dispositivos virtuales y enumera los físicos."""

    def __init__(self, pactl: str = "pactl") -> None:
        self.pactl = pactl
        self._lock = threading.RLock()

    # -- infraestructura ------------------------------------------------------

    def available(self) -> bool:
        return shutil.which(self.pactl) is not None

    def _pactl(self, *args: str, timeout: float = 8.0) -> str:
        if not self.available():
            raise VirtualAudioError(
                "no se encontró 'pactl'; instala pipewire-pulse y pulseaudio-utils"
            )
        try:
            proc = subprocess.run(
                [self.pactl, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                env=_clean_env(),
            )
        except FileNotFoundError as exc:
            raise VirtualAudioError("no se encontró 'pactl' en el sistema") from exc
        except subprocess.TimeoutExpired as exc:
            raise VirtualAudioError("pactl tardó demasiado en responder") from exc
        except OSError as exc:
            raise VirtualAudioError(f"no se pudo ejecutar pactl: {exc}") from exc
        if proc.returncode != 0:
            message = (proc.stderr or proc.stdout or "").strip().splitlines()
            detail = message[-1] if message else f"código {proc.returncode}"
            raise VirtualAudioError(f"pactl falló: {detail}")
        return proc.stdout

    def _short_names(self, kind: str) -> set[str]:
        output = self._pactl("list", "short", kind)
        names: set[str] = set()
        for line in output.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and parts[1]:
                names.add(parts[1])
        return names

    # -- estado y creación ----------------------------------------------------

    def virtual_status(self) -> dict[str, Any]:
        try:
            sinks = self._short_names("sinks")
            sources = self._short_names("sources")
        except VirtualAudioError as exc:
            return {
                "ready": False,
                "call_sink": False,
                "mic_sink": False,
                "mic_source": False,
                "error": str(exc),
            }
        status = {
            "ready": CALL_SINK in sinks and MIC_SINK in sinks and MIC_SOURCE in sources,
            "call_sink": CALL_SINK in sinks,
            "mic_sink": MIC_SINK in sinks,
            "mic_source": MIC_SOURCE in sources,
            "error": "",
        }
        missing = []
        if not status["call_sink"]:
            missing.append(VISIBLE_CALL_DESCRIPTION)
        if not status["mic_source"]:
            missing.append(VISIBLE_MIC_DESCRIPTION)
        if missing:
            status["error"] = "faltan dispositivos virtuales: " + ", ".join(missing)
        return status

    def ensure_virtual_devices(self) -> dict[str, Any]:
        """Crea los dispositivos que falten sin tocar los existentes."""
        with self._lock:
            return self._ensure_virtual_devices_locked()

    def _ensure_virtual_devices_locked(self) -> dict[str, Any]:
        loaded: list[str] = []
        try:
            sinks = self._short_names("sinks")
            sources = self._short_names("sources")
            if CALL_SINK not in sinks:
                self._pactl(
                    "load-module",
                    "module-null-sink",
                    f"sink_name={CALL_SINK}",
                    f"sink_properties=device.description={CALL_DESCRIPTION}",
                )
                loaded.append("call_sink")
            if MIC_SINK not in sinks:
                self._pactl(
                    "load-module",
                    "module-null-sink",
                    f"sink_name={MIC_SINK}",
                    f"sink_properties=device.description={MIC_SINK_DESCRIPTION}",
                )
                loaded.append("mic_sink")
            if MIC_SOURCE not in sources:
                self._pactl(
                    "load-module",
                    "module-remap-source",
                    f"master={MIC_SINK}.monitor",
                    f"source_name={MIC_SOURCE}",
                    f"source_properties=device.description={MIC_DESCRIPTION}",
                )
                loaded.append("mic_source")
        except VirtualAudioError as exc:
            status = self.virtual_status()
            status["error"] = status.get("error") or str(exc)
            status["loaded"] = loaded
            return status
        status = self.virtual_status()
        status["loaded"] = loaded
        return status

    # -- dispositivos físicos -------------------------------------------------

    @staticmethod
    def _parse_device_blocks(text: str, kind: str) -> list[dict[str, str]]:
        devices: list[dict[str, str]] = []
        pattern = re.compile(rf"(?m)^{kind} #(\d+)\s*$")
        matches = list(pattern.finditer(text))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            block = text[match.start():end]
            name_match = re.search(r"(?m)^\s*Name:\s*(.+?)\s*$", block)
            desc_match = re.search(r"(?m)^\s*Description:\s*(.+?)\s*$", block)
            if not name_match:
                continue
            name = name_match.group(1).strip()
            description = desc_match.group(1).strip() if desc_match else name
            description = description.replace("\u00a0", " ")
            if not description or description == "(null)":
                description = name
            devices.append({"name": name, "description": description})
        return devices

    @staticmethod
    def _is_virtual(name: str) -> bool:
        return name.startswith("seamless_driver")

    def list_devices(self) -> dict[str, list[dict[str, str]]]:
        """Devuelve micrófonos y salidas físicas (excluye los virtuales)."""
        microphones: list[dict[str, str]] = []
        outputs: list[dict[str, str]] = []
        try:
            sink_text = self._pactl("list", "sinks")
            source_text = self._pactl("list", "sources")
        except VirtualAudioError:
            return {"microphones": microphones, "outputs": outputs}

        for item in self._parse_device_blocks(sink_text, "Sink"):
            if not self._is_virtual(item["name"]):
                outputs.append(item)
        for item in self._parse_device_blocks(source_text, "Source"):
            name = item["name"]
            if self._is_virtual(name) or name.endswith(".monitor"):
                continue
            microphones.append(item)

        if not outputs or not microphones:
            # Respaldo por si la salida completa no se puede interpretar.
            try:
                if not outputs:
                    for name in sorted(self._short_names("sinks")):
                        if not self._is_virtual(name):
                            outputs.append({"name": name, "description": name})
                if not microphones:
                    for name in sorted(self._short_names("sources")):
                        if not self._is_virtual(name) and not name.endswith(".monitor"):
                            microphones.append({"name": name, "description": name})
            except VirtualAudioError:
                pass
        return {"microphones": microphones, "outputs": outputs}

    # -- limpieza -------------------------------------------------------------

    def teardown(self) -> list[str]:
        """Descarga los módulos virtuales creados por esta app."""
        with self._lock:
            return self._teardown_locked()

    def _teardown_locked(self) -> list[str]:
        try:
            text = self._pactl("list", "modules")
        except VirtualAudioError:
            return []
        unloaded: list[str] = []
        blocks = re.split(r"(?m)^(?=Module #\d+)", text)
        for block in blocks:
            header = re.match(r"Module #(\d+)", block)
            if not header:
                continue
            name_match = re.search(r"(?m)^\s*Name:\s*(\S+)\s*$", block)
            if not name_match:
                continue
            module_name = name_match.group(1).strip()
            spec = _OUR_MODULES.get(module_name)
            if not spec:
                continue
            arg_key, values = spec
            if not any(f"{arg_key}={value}" in block for value in values):
                continue
            module_id = header.group(1)
            try:
                self._pactl("unload-module", module_id)
                unloaded.append(module_id)
            except VirtualAudioError:
                continue
        return unloaded
