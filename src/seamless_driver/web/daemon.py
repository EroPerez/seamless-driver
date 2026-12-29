#!/usr/bin/env python3
"""Servicio local de Seamless Driver (sin interfaz gráfica).

Escucha solo en ``127.0.0.1:8766``, mantiene los dispositivos virtuales de
PipeWire, controla el motor de audio y expone una API JSON local que usa la
app GTK4. Se instala como servicio de usuario de systemd.
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

import argparse
import errno
import json
import os
import signal
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from seamless_driver.engines import local as local_pipeline, openvoice
from seamless_driver.web.server import STATIC_DIR, ApiError, SeamlessHandler
from seamless_driver.audio.bridge import AudioBridge, AudioBridgeError
from seamless_driver.core.config import ConfigStore
from seamless_driver.audio.devices import VirtualAudioManager, create_audio_manager

VERSION = "3.2.0"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("SEAMLESS_DRIVER_DAEMON_PORT", "8766"))
MAX_JSON_BODY = 1024 * 1024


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
        self.audio = audio or create_audio_manager(self.store.get)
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
            "local": local_pipeline.status(cfg),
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


class DaemonHandler(SeamlessHandler):
    """La interfaz y sus herramientas (web/server.py) más el control del puente."""

    server_version = f"SeamlessDriverDaemon/{VERSION}"

    @property
    def context(self) -> DaemonContext:
        return self.server.context  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("SEAMLESS_DRIVER_DEBUG") == "1":
            sys.stderr.write("[seamless-daemon] %s %s\n" % (self.command, self.path))

    # -- helpers --------------------------------------------------------------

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

    def _check_origin(self) -> None:
        """Impide que una web ajena abierta en el navegador controle el puente."""
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"):
            self.close_connection = True
            raise ApiError("origen no permitido", 403, "forbidden")

    # -- routing --------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        try:
            self._check_host()
            if path == "/api/state":
                self._json(self.context.snapshot())
            elif path == "/api/devices":
                self._json(self.context.refresh_audio(force=True))
            elif path == "/api/version":
                self._json({"version": VERSION, "pid": os.getpid()})
            else:
                super().do_GET()
        except ApiError as exc:
            self._error_json(exc.status, str(exc), exc.code)
        except Exception as exc:  # pragma: no cover - red de seguridad
            traceback.print_exc()
            self._error_json(500, "error interno del servicio", "internal")

    def do_PUT(self) -> None:  # noqa: N802
        try:
            self._check_host()
            self._check_origin()
        except ApiError as exc:
            self._error_json(exc.status, str(exc), exc.code)
            return
        super().do_PUT()

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        try:
            self._check_host()
            self._check_origin()
            if path == "/api/bridge/start":
                self._bridge_action("start")
            elif path == "/api/bridge/stop":
                self._bridge_action("stop")
            elif path == "/api/bridge/restart":
                self._bridge_action("restart")
            elif path in ("/api/bridge/mute", "/api/bridge/unmute"):
                self.context.bridge.set_muted(path.endswith("/mute"))
                self._json(self.context.snapshot())
            elif path == "/api/voice-test":
                self._voice_test()
            elif path == "/api/turns/clear":
                self.context.bridge.clear_turns()
                self._json(self.context.snapshot())
            elif path == "/api/devices/refresh":
                self._json(self.context.refresh_audio(force=True))
            elif path == "/api/voice-reference":
                self._save_voice_reference()
            else:
                super().do_POST()
        except ApiError as exc:
            self._error_json(exc.status, str(exc), exc.code)
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            self._error_json(500, "error interno del servicio", "internal")

    def _voice_test(self) -> None:
        try:
            audio = local_pipeline.get_default_pipeline().voice_test(self.context.store.get())
        except local_pipeline.LocalPipelineError as exc:
            self._error_json(502, str(exc), "local_engine")
            return
        self._send(200, audio, "audio/wav")

    # El navegador no puede dar una ruta local: la grabación se sube y se guarda.
    def _save_voice_reference(self) -> None:
        audio = self._read_body(20 * 1024 * 1024)
        target = self.context.store.path.parent / "voice-reference.wav"
        target.parent.mkdir(parents=True, exist_ok=True)
        draft = target.with_suffix(".tmp")
        try:
            draft.write_bytes(audio)
            local_pipeline.validate_reference(str(draft))
            os.replace(draft, target)
        except ValueError as exc:
            raise ApiError(str(exc)) from exc
        finally:
            draft.unlink(missing_ok=True)
        # La transcripción se propone con el propio reconocedor; el usuario la corrige.
        cfg = self.context.store.get()
        try:
            transcript = local_pipeline.get_default_pipeline().transcribe(
                audio, language=cfg["language_a"], cfg=cfg)
        except local_pipeline.LocalPipelineError:
            transcript = ""
        self._json({"path": str(target), "transcript": transcript})

    # -- acciones -------------------------------------------------------------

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
        except (AudioBridgeError, ValueError, OSError) as exc:
            self._json(
                {"error": str(exc), "code": "bridge_error", "state": self.context.snapshot()},
                502,
            )
            return
        except Exception as exc:
            self._error_json(500, "error interno del servicio", "internal")
            return
        self._json(self.context.snapshot())


class _Server(ThreadingHTTPServer):
    # En Windows SO_REUSEADDR permitiría dos servicios en el mismo puerto.
    allow_reuse_address = os.name != "nt"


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
    server = _Server((host, port), DaemonHandler)
    server.daemon_threads = True
    server.context = ctx  # type: ignore[attr-defined]
    server.store = ctx.store  # type: ignore[attr-defined]
    server.static_dir = STATIC_DIR  # type: ignore[attr-defined]
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Servicio local de Seamless Driver")
    parser.add_argument("--host", default=DEFAULT_HOST, help="interfaz (por defecto 127.0.0.1)")
    parser.add_argument(
        "--allow-network",
        action="store_true",
        help="permite escuchar fuera de 127.0.0.1 (no recomendado; el servicio no se autentica)",
    )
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
    parser.add_argument("--open", action="store_true", help="abre el panel en el navegador")
    args = parser.parse_args(argv)

    if args.teardown_audio:
        manager = create_audio_manager()
        unloaded = manager.teardown()
        print(f"Módulos virtuales descargados: {', '.join(unloaded) or 'ninguno'}")
        return 0

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        if not args.allow_network:
            print(
                f"Error: «{args.host}» no es una dirección local. El servicio está pensado para "
                "127.0.0.1 y solo atiende peticiones con Host local; si de verdad quieres escuchar "
                "en la red, repite con --allow-network (sin autenticación: no lo expongas).",
                file=sys.stderr,
            )
            return 2
        print(
            "Aviso: el servicio local no tiene autenticación; no lo expongas en redes no confiables.",
            file=sys.stderr,
        )

    config_file = Path(args.config).expanduser() if args.config else None
    store = ConfigStore(config_file)
    audio = create_audio_manager(store.get)
    bridge = AudioBridge(store, audio=audio)
    context = DaemonContext(store=store, audio=audio, bridge=bridge, port=args.port)
    try:
        server = create_server(args.host, args.port, context=context)
    except OSError as exc:
        # Si ya hay otro daemon local, se considera arranque idempotente.
        if exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10048:
            if args.open:
                webbrowser.open(f"http://127.0.0.1:{args.port}/")
            print(f"Seamless Driver daemon ya está escuchando en {args.host}:{args.port}")
            return 0
        print(f"Error: no puedo abrir {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 1

    context.start_housekeeping()
    print(f"Seamless Driver daemon en http://{args.host}:{args.port}")
    print(f"Configuración: {store.path}")
    sys.stdout.flush()
    if args.open:
        webbrowser.open(f"http://127.0.0.1:{args.port}/")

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
        openvoice.close_cloner()
        try:
            audio.teardown()
        except Exception:
            pass
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
