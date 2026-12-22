#!/usr/bin/env python3
"""Servicio local de Seamless Driver (sin interfaz gráfica).

Escucha solo en ``127.0.0.1:8766``, mantiene los dispositivos virtuales de
PipeWire, controla el motor de audio y expone una API JSON local que usa la
app GTK4. Se instala como servicio de usuario de systemd.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import local_pipeline
from audio_bridge import AudioBridge, AudioBridgeError
from seamless_driver import ConfigStore, SeamlessDriver, SeamlessError, validate_config
from virtual_audio import VirtualAudioManager

VERSION = "2.0.0"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("SEAMLESS_DRIVER_DAEMON_PORT", "8766"))
MAX_JSON_BODY = 1024 * 1024


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "bad_request") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class DaemonContext:
    """Estado compartido entre el servidor HTTP y el motor de audio."""

    def __init__(
        self,
        *,
        store: ConfigStore | None = None,
        audio: VirtualAudioManager | None = None,
        bridge: AudioBridge | None = None,
        port: int = DEFAULT_PORT,
    ) -> None:
        self.store = store or ConfigStore()
        self.audio = audio or VirtualAudioManager()
        self.bridge = bridge or AudioBridge(self.store, audio=self.audio)
        self.port = port
        self.started_at = time.time()
        self._cache_lock = threading.RLock()
        self._cache_time = 0.0
        self._devices_cache: dict[str, list[dict[str, str]]] = {
            "microphones": [],
            "outputs": [],
        }
        self._virtual_cache: dict[str, Any] = {
            "ready": False,
            "call_sink": False,
            "mic_sink": False,
            "mic_source": False,
            "error": "comprobando dispositivos…",
        }
        self._stop_event = threading.Event()
        self._housekeeping: threading.Thread | None = None

    # -- audio y dispositivos -------------------------------------------------

    def refresh_audio(self, *, force: bool = False, ensure: bool = True) -> dict[str, Any]:
        with self._cache_lock:
            now = time.monotonic()
            if not force and self._cache_time and now - self._cache_time < 2.0:
                return {
                    "devices": self._copy_devices(),
                    "virtual": dict(self._virtual_cache),
                }
        if ensure:
            virtual = self.audio.ensure_virtual_devices()
        else:
            virtual = self.audio.virtual_status()
        devices = self.audio.list_devices()
        with self._cache_lock:
            self._devices_cache = devices
            self._virtual_cache = virtual
            self._cache_time = time.monotonic()
            return {
                "devices": self._copy_devices(),
                "virtual": dict(self._virtual_cache),
            }

    def _copy_devices(self) -> dict[str, list[dict[str, str]]]:
        return {
            "microphones": [dict(item) for item in self._devices_cache.get("microphones", [])],
            "outputs": [dict(item) for item in self._devices_cache.get("outputs", [])],
        }

    def audio_snapshot(self) -> dict[str, Any]:
        with self._cache_lock:
            fresh = bool(self._cache_time)
            devices = self._copy_devices()
            virtual = dict(self._virtual_cache)
        if not fresh:
            data = self.refresh_audio(force=True)
            devices = data["devices"]
            virtual = data["virtual"]
        return {"devices": devices, "virtual": virtual}

    # -- estado ---------------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        cfg = self.store.get()
        audio_state = self.audio_snapshot()
        return {
            "daemon": {
                "version": VERSION,
                "pid": os.getpid(),
                "port": self.port,
                "started_at": self.started_at,
            },
            "config": cfg,
            "bridge": self.bridge.snapshot(),
            "devices": audio_state["devices"],
            "virtual": audio_state["virtual"],
            "local": local_pipeline.status(),
        }

    def start_housekeeping(self) -> None:
        if self._housekeeping is not None and self._housekeeping.is_alive():
            return
        self._stop_event.clear()
        self._housekeeping = threading.Thread(
            target=self._housekeeping_loop, name="seamless-housekeeping", daemon=True
        )
        self._housekeeping.start()

    def stop_housekeeping(self) -> None:
        self._stop_event.set()
        thread = self._housekeeping
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._housekeeping = None

    def _housekeeping_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.refresh_audio(force=True, ensure=True)
            except Exception as exc:  # pragma: no cover - red de seguridad
                with self._cache_lock:
                    self._virtual_cache = {
                        "ready": False,
                        "call_sink": False,
                        "mic_sink": False,
                        "mic_source": False,
                        "error": str(exc),
                    }
            self._stop_event.wait(3.0)


class DaemonHandler(BaseHTTPRequestHandler):
    server_version = f"SeamlessDriverDaemon/{VERSION}"
    protocol_version = "HTTP/1.1"

    @property
    def context(self) -> DaemonContext:
        return self.server.context  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("SEAMLESS_DRIVER_DEBUG") == "1":
            sys.stderr.write("[seamless-daemon] %s %s\n" % (self.command, self.path))

    # -- helpers --------------------------------------------------------------

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, status: int, message: str, code: str = "error") -> None:
        self._json({"error": message, "code": code}, status)

    def _read_json(self, *, optional: bool = False) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None or raw_length == "0":
            if optional:
                return {}
            raise ApiError("falta el cuerpo JSON")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ApiError("Content-Length inválido") from exc
        if length < 0 or length > MAX_JSON_BODY:
            raise ApiError("cuerpo JSON demasiado grande", 413, "too_large")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ApiError("petición incompleta")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError("JSON inválido") from exc
        if not isinstance(data, dict):
            raise ApiError("se esperaba un objeto JSON")
        return data

    # -- routing --------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/api/state":
                self._json(self.context.snapshot())
            elif path == "/api/config":
                self._json({"config": self.context.store.get()})
            elif path == "/api/devices":
                data = self.context.refresh_audio(force=True)
                self._json(data)
            elif path == "/api/health":
                self._health({})
            elif path == "/api/version":
                self._json({"version": VERSION, "pid": os.getpid()})
            else:
                self._error(404, "ruta no encontrada", "not_found")
        except ApiError as exc:
            self._error(exc.status, str(exc), exc.code)
        except Exception as exc:  # pragma: no cover - red de seguridad
            traceback.print_exc()
            self._error(500, f"error interno: {exc}", "internal")

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_PUT(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/api/config":
                patch = self._read_json()
                try:
                    updated = self.context.store.update(patch)
                except ValueError as exc:
                    raise ApiError(str(exc)) from exc
                self._json({"config": updated})
            else:
                self._error(404, "ruta no encontrada", "not_found")
        except ApiError as exc:
            self._error(exc.status, str(exc), exc.code)
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            self._error(500, f"error interno: {exc}", "internal")

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/api/health":
                self._health(self._read_json(optional=True))
            elif path == "/api/bridge/start":
                self._bridge_action("start")
            elif path == "/api/bridge/stop":
                self._bridge_action("stop")
            elif path == "/api/bridge/restart":
                self._bridge_action("restart")
            elif path == "/api/turns/clear":
                self.context.bridge.clear_turns()
                self._json(self.context.snapshot())
            elif path == "/api/devices/refresh":
                data = self.context.refresh_audio(force=True)
                self._json(data)
            else:
                self._error(404, "ruta no encontrada", "not_found")
        except ApiError as exc:
            self._error(exc.status, str(exc), exc.code)
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            self._error(500, f"error interno: {exc}", "internal")

    # -- acciones -------------------------------------------------------------

    def _health(self, overrides: dict[str, Any]) -> None:
        cfg = self.context.store.get()
        if overrides:
            candidate = dict(cfg)
            for key in ("base_url", "timeout_s", "api_key"):
                if key in overrides:
                    candidate[key] = overrides[key]
            try:
                cfg = validate_config(candidate)
            except ValueError as exc:
                raise ApiError(str(exc)) from exc
        driver = SeamlessDriver.from_config(cfg)
        # La comprobación de estado debe responder rápido aunque el servidor
        # remoto esté caído o inalcanzable.
        driver.timeout = min(driver.timeout, 8.0)
        try:
            health = driver.health()
            self._json({"ok": True, "base_url": driver.base_url, "health": health})
        except SeamlessError as exc:
            self._json({"ok": False, "base_url": driver.base_url, "error": str(exc)})

    def _bridge_action(self, action: str) -> None:
        bridge = self.context.bridge
        try:
            if action == "start":
                bridge.start()
            elif action == "stop":
                bridge.stop()
            elif action == "restart":
                bridge.stop()
                bridge.start()
        except (AudioBridgeError, SeamlessError, ValueError, OSError) as exc:
            self._json(
                {"error": str(exc), "code": "bridge_error", "state": self.context.snapshot()},
                502,
            )
            return
        except Exception as exc:
            self._error(500, f"error interno: {exc}", "internal")
            return
        self._json(self.context.snapshot())


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    context: DaemonContext | None = None,
    store: ConfigStore | None = None,
    audio: VirtualAudioManager | None = None,
    bridge: AudioBridge | None = None,
) -> ThreadingHTTPServer:
    ctx = context or DaemonContext(store=store, audio=audio, bridge=bridge, port=port)
    server = ThreadingHTTPServer((host, port), DaemonHandler)
    server.daemon_threads = True
    server.context = ctx  # type: ignore[attr-defined]
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Servicio local de Seamless Driver")
    parser.add_argument("--host", default=DEFAULT_HOST, help="interfaz (por defecto 127.0.0.1)")
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"puerto local (por defecto {DEFAULT_PORT})",
    )
    parser.add_argument("--config", help="ruta alternativa de config.json")
    parser.add_argument(
        "--teardown-audio",
        action="store_true",
        help="descarga los dispositivos virtuales y termina",
    )
    args = parser.parse_args(argv)

    if args.teardown_audio:
        manager = VirtualAudioManager()
        unloaded = manager.teardown()
        print(f"Módulos virtuales descargados: {', '.join(unloaded) or 'ninguno'}")
        return 0

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(
            "Aviso: el servicio local no tiene autenticación; no lo expongas en redes no confiables.",
            file=sys.stderr,
        )

    config_file = Path(args.config).expanduser() if args.config else None
    store = ConfigStore(config_file)
    audio = VirtualAudioManager()
    bridge = AudioBridge(store, audio=audio)
    context = DaemonContext(store=store, audio=audio, bridge=bridge, port=args.port)
    try:
        server = create_server(args.host, args.port, context=context)
    except OSError as exc:
        # Si ya hay otro daemon local, se considera arranque idempotente.
        if getattr(exc, "errno", None) in (98, 48):
            print(f"Seamless Driver daemon ya está escuchando en {args.host}:{args.port}")
            return 0
        print(f"Error: no puedo abrir {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 1

    context.start_housekeeping()
    print(f"Seamless Driver daemon en http://{args.host}:{args.port}")
    print(f"Configuración: {store.path}")
    print(f"API SeamlessM4T: {store.get()['base_url']}")
    sys.stdout.flush()

    stopping = threading.Event()

    def request_shutdown(signum: int, _frame: Any) -> None:
        if stopping.is_set():
            return
        stopping.set()
        threading.Thread(target=server.shutdown, name="seamless-shutdown", daemon=True).start()

    signal.signal(signal.SIGTERM, request_shutdown)
    signal.signal(signal.SIGINT, request_shutdown)

    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        bridge.stop()
        context.stop_housekeeping()
        local_pipeline.close_default_pipeline()
        try:
            audio.teardown()
        except Exception:
            pass
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
