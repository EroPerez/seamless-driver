"""Hex (https://github.com/anomalyco/hex) como reconocedor de voz opcional.

Hex es otra app de dictado, instalada aparte. Si está abierta se usa su API
local, cuyo puerto y clave publica en ``local-api.json``; si no, se arranca solo
su servicio (``hex service --embedded``), que termina al cerrar su entrada. Todo
ocurre en 127.0.0.1 y nunca se le pide que descargue un modelo.

Solo biblioteca estándar: lo usan el servicio y el proceso de los motores.
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

API_VERSION = "2"
START_TIMEOUT = 15.0
QUICK_TIMEOUT = 5.0
BUSY_WAIT = 1.5  # Hex atiende un audio cada vez
RETRY_AFTER = 30.0  # tras un fallo, los turnos siguientes no lo vuelven a esperar
MODELS_TTL = 30.0


class HexError(RuntimeError):
    """Hex no está, no responde o no puede con esa petición."""


class HexBusy(HexError):
    """Hex está con otro audio; no es un fallo."""


def data_dir() -> Path:
    override = os.environ.get("HEX_APPLICATION_SUPPORT_DIR")
    if override:
        return Path(override)
    if sys.platform == "darwin":
        return Path("~/Library/Application Support/hex").expanduser()
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or "~/AppData/Roaming").expanduser() / "hex"
    return Path(os.environ.get("XDG_DATA_HOME") or "~/.local/share").expanduser() / "hex"


def _read(name: str) -> dict[str, Any]:
    try:
        value = json.loads((data_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def executable() -> Path | None:
    """El programa de Hex. Otros programas se llaman igual: solo vale si Hex ya tiene datos."""
    if not data_dir().is_dir():
        return None
    # El servicio de systemd no suele tener ~/.local/bin en el PATH.
    options = [Path("~/.local/bin/hex").expanduser()]
    if sys.platform == "darwin":
        options = [root / "Hex.app/Contents/MacOS/hex" for root in (Path("/Applications"), Path("~/Applications").expanduser())]
    found = shutil.which("hex")
    for path in [*options, *([Path(found)] if found else [])]:
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None


def available() -> bool:
    """Hex está abierto o instalado. Solo mira archivos: se consulta a menudo."""
    return (data_dir() / "local-api.json").is_file() or executable() is not None


def _speaks(model: dict[str, Any], language: str) -> bool:
    return "*" in model["languages"] or language in model["languages"]


def hex_language(short: str) -> str:
    return "nb" if short == "no" else short


class HexClient:
    """Conexión con Hex. Solo la usa un hilo a la vez."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[bytes] | None = None
        self._own: tuple[int, str] | None = None  # puerto y clave del servicio propio
        self._models: tuple[tuple[int, str] | None, float, list[dict[str, Any]]] = (None, 0.0, [])
        self._failed: tuple[float, str] = (0.0, "")

    def close(self) -> None:
        proc, self._proc, self._own = self._proc, None, None
        if proc is None:
            return
        for stream in (proc.stdin, proc.stdout):
            try:
                stream.close()  # sin entrada, el servicio termina solo
            except OSError:
                pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    # -- conexión -------------------------------------------------------------

    def _endpoint(self) -> tuple[int, str]:
        """La app abierta o, si no lo está, un servicio propio."""
        found = _read("local-api.json")
        if found:
            address = (found.get("port"), found.get("token"))
            if isinstance(address[0], int) and isinstance(address[1], str) and self._alive(address):
                if str(found.get("apiVersion")) != API_VERSION:
                    raise HexError("esta versión de Hex no es compatible.")
                self.close()
                return address
        if self._own and self._proc is not None and self._proc.poll() is None:
            return self._own
        self.close()
        return self._start()

    def _alive(self, address: tuple[int, str]) -> bool:
        # Tras un cierre inesperado el archivo se queda, y el puerto puede ser de otro programa.
        try:
            return self._call(address, "GET", "/health", timeout=QUICK_TIMEOUT)[0] == 200
        except HexError:
            return False

    def _start(self) -> tuple[int, str]:
        program = executable()
        if program is None:
            raise HexError("no está abierto ni instalado.")
        try:
            proc = subprocess.Popen(
                [str(program), "service", "--embedded"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            raise HexError("no se pudo iniciar.") from exc
        self._proc = proc
        lines: list[bytes] = []
        reader = threading.Thread(target=lambda: lines.append(proc.stdout.readline()), daemon=True)
        reader.start()
        reader.join(START_TIMEOUT)
        try:
            ready = json.loads(lines[0])
            url = urlsplit(ready["url"])
            valid = ready["type"] == "ready" and url.scheme == "http" and url.hostname == "127.0.0.1"
            address, version = (url.port, str(ready["token"])), str(ready["apiVersion"])
        except (IndexError, KeyError, TypeError, ValueError):
            valid = False
        if not valid or not address[0]:
            if reader.is_alive():  # no se puede cerrar una tubería que otro hilo está leyendo
                proc.kill()
                reader.join()
            self.close()
            raise HexError("no se pudo iniciar.")
        if version != API_VERSION:
            self.close()
            raise HexError("esta versión de Hex no es compatible.")
        self._own = address
        return address

    @staticmethod
    def _call(address: tuple[int, str], method: str, path: str, body: bytes | None = None,
              *, timeout: float) -> tuple[int, Any]:
        port, token = address
        # http.client no usa el proxy del sistema: el audio no sale del equipo.
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        headers = {"Authorization": f"Bearer {token}", "Connection": "close"}
        if body is not None:
            headers["Content-Type"] = "audio/wav"
        try:
            connection.request(method, path, body=body, headers=headers)
            reply = connection.getresponse()
            data = reply.read()
        except TimeoutError as exc:
            raise HexError("tardó demasiado en responder.") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise HexError("no responde.") from exc
        finally:
            connection.close()
        try:
            return reply.status, json.loads(data) if data else None
        except ValueError:
            return reply.status, None

    # -- modelos --------------------------------------------------------------

    def models(self) -> list[dict[str, Any]]:
        """Modelos que ya están descargados y comprobados en Hex."""
        return self._list(self._endpoint())

    def _list(self, address: tuple[int, str]) -> list[dict[str, Any]]:
        known, when, models = self._models
        if known == address and models and time.monotonic() - when < MODELS_TTL:
            return models
        status, reply = self._call(address, "GET", "/models", timeout=QUICK_TIMEOUT)
        if status != 200 or not isinstance(reply, list):
            raise HexError("no responde.")
        models = [
            {"id": str(item["id"]), "name": str(item.get("name") or item["id"]),
             "languages": [str(code) for code in item.get("languages") or []]}
            for item in reply if isinstance(item, dict) and item.get("id") and item.get("installed") and item.get("verified")]
        self._models = (address, time.monotonic(), models)
        return models

    def _choose(self, models: list[dict[str, Any]], wanted: str, language: str) -> str:
        """El modelo pedido, el elegido en Hex o el primero que admita el idioma."""
        chosen = _read("settings.json").get("transcription")
        selected = chosen.get("model") if isinstance(chosen, dict) else ""
        usable = [model["id"] for model in models if _speaks(model, language)]
        for name in (wanted, selected, *usable):
            if name in usable:
                return name
        raise HexError("no tiene ningún modelo descargado para este idioma.")

    # -- reconocimiento -------------------------------------------------------

    def transcribe(self, wav: bytes, language: str, wanted: str = "", *, timeout: float) -> str:
        """Texto de un WAV. ``language`` es el código corto de la app."""
        until, reason = self._failed
        if time.monotonic() < until:
            raise HexError(reason)
        try:
            text = self._transcribe(wav, hex_language(language), wanted, timeout)
        except HexBusy:
            raise
        except HexError as exc:
            self._failed = (time.monotonic() + RETRY_AFTER, str(exc))
            self._models = (None, 0.0, [])
            raise
        self._failed = (0.0, "")
        return text

    def forget_failure(self) -> None:
        self._failed = (0.0, "")

    def _transcribe(self, wav: bytes, language: str, wanted: str, timeout: float) -> str:
        address = self._endpoint()
        model = self._choose(self._list(address), wanted, language)
        path = "/transcriptions?" + urlencode({"model": model, "language": language})
        deadline = time.monotonic() + BUSY_WAIT
        while True:
            status, reply = self._call(address, "POST", path, wav, timeout=timeout)
            if status != 429:
                break
            if time.monotonic() >= deadline:
                raise HexBusy("está ocupado con otro audio.")
            time.sleep(0.1)
        if status == 200 and isinstance(reply, dict) and isinstance(reply.get("transcript"), str):
            return reply["transcript"]
        code = reply.get("code") if isinstance(reply, dict) else None
        if code == "model-not-ready":
            raise HexError("no tiene ningún modelo descargado para este idioma.")
        raise HexError(f"devolvió un error ({code or status}).")


def models() -> list[dict[str, Any]]:
    """Consulta suelta para los ajustes; no deja nada en marcha."""
    client = HexClient()
    try:
        return client.models()
    finally:
        client.close()
