"""Interfaz web de Seamless Driver y su API HTTP local.

El servicio (``web/daemon.py``) hereda de aquí y añade el control del puente.
Todo se procesa en este equipo con los motores de ``engines/``.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from seamless_driver.paths import ROOT
from seamless_driver.i18n import EN, ICONS
from seamless_driver.core.config import ConfigStore
from seamless_driver.engines import hex, openvoice
from seamless_driver.engines import local as local_pipeline
from seamless_driver.engines.catalog import ENGINES, LANGUAGE_INFO, NEUTTS_VOICES

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
MAX_JSON_BODY = 2 * 1024 * 1024
MAX_AUDIO_BODY = 40 * 1024 * 1024

# Solo estas direcciones pueden ser el Host de una petición: bloquea el DNS
# rebinding, donde un dominio ajeno resuelve a 127.0.0.1 y suplanta al servicio.
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# La interfaz solo carga recursos del propio servicio; el audio de prueba viaja
# en URL blob:. script-src 'self' impide inyección de scripts (la UI ya usa
# textContent); frame-ancestors evita el clickjacking.
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "font-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".ico": "image/x-icon",
    ".ttf": "font/ttf",
    ".txt": "text/plain; charset=utf-8",
}


ASSETS_DIR = ROOT / "assets"
ICON_ROUTES = {"/icon.svg": "io.github.seamlessdriver.App.svg", "/favicon.ico": "seamless-driver.ico"}


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "bad_request") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class SeamlessHandler(BaseHTTPRequestHandler):
    server_version = "SeamlessDriverApp/1.0"
    protocol_version = "HTTP/1.1"

    # -- helpers --------------------------------------------------------------

    @property
    def store(self) -> ConfigStore:
        return self.server.store  # type: ignore[attr-defined]

    @property
    def static_dir(self) -> Path:
        return self.server.static_dir  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("SEAMLESS_DRIVER_DEBUG") == "1" and self.path.startswith("/api/"):
            sys.stderr.write("[seamless-app] %s %s\n" % (self.command, self.path.split("?")[0]))

    def _url(self) -> urllib.parse.ParseResult:
        return urllib.parse.urlparse(self.path)

    def _send(self, status: int, body: bytes, content_type: str, *,
              headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        if headers:
            for key, value in headers.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error_json(self, status: int, message: str, code: str = "error") -> None:
        self._json({"error": message, "code": code}, status)

    def _read_body(self, limit: int) -> bytes:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ApiError("falta Content-Length", 411, "length_required")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ApiError("Content-Length inválido") from exc
        if length <= 0:
            raise ApiError("el cuerpo de la petición está vacío")
        if length > limit:
            raise ApiError("el cuerpo de la petición es demasiado grande", 413, "too_large")
        data = self.rfile.read(length)
        if len(data) != length:
            raise ApiError("petición incompleta")
        return data

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_body(MAX_JSON_BODY)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError("JSON inválido") from exc
        if not isinstance(data, dict):
            raise ApiError("se esperaba un objeto JSON")
        return data

    def _query_one(self, name: str, default: str) -> str:
        values = urllib.parse.parse_qs(self._url().query).get(name)
        return values[0] if values and values[0] else default

    def _check_host(self) -> None:
        """Exige un Host local en cada petición: neutraliza el DNS rebinding.

        La comprobación de Origin sola no basta: con rebinding el navegador
        manda ``Origin`` y ``Host`` con el dominio del atacante y coinciden.
        """
        host = self.headers.get("Host")
        if not host:
            self.close_connection = True
            raise ApiError("falta la cabecera Host", 400, "bad_request")
        try:
            hostname = urllib.parse.urlsplit(f"//{host}").hostname
        except ValueError:
            hostname = None
        if not hostname or hostname.lower() not in LOCAL_HOSTS:
            self.close_connection = True
            raise ApiError("host no permitido", 403, "forbidden")

    def _check_config_paths(self, patch: dict[str, Any]) -> None:
        """voice_reference no puede MOVERSE fuera de la carpeta de configuración.

        La grabación la sube el servicio a una ruta fija (``voice-reference.wav``);
        una ruta ajena solo puede estar guardada de antes (CLI o config.json a
        mano) y las interfaces la reenvían en cada guardado, así que repetirla
        se permite. Lo que se rechaza es señalar por HTTP una ruta ajena nueva.
        """
        ref = str(patch.get("voice_reference") or "").strip()
        if not ref or ref == str(self.store.get()["voice_reference"]).strip():
            return
        config_dir = self.store.path.parent.resolve()
        try:
            target = Path(ref).expanduser().resolve()
        except OSError as exc:
            raise ApiError("voice_reference no es una ruta válida") from exc
        if not target.is_relative_to(config_dir):
            raise ApiError("voice_reference debe estar en la carpeta de configuración")

    # -- routing --------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        parsed = self._url()
        try:
            self._check_host()
            if parsed.path == "/":
                self._serve_static("index.html")
            elif parsed.path in ICON_ROUTES:
                # El mismo icono que la app de escritorio.
                icon = ASSETS_DIR / ICON_ROUTES[parsed.path]
                self._send(200, icon.read_bytes(), CONTENT_TYPES[icon.suffix])
            elif parsed.path.startswith("/static/"):
                self._serve_static(parsed.path[len("/static/"):])
            elif parsed.path == "/api/i18n.js":
                # Se carga antes que el resto de scripts: los textos existen desde el principio.
                data = {"setting": self.store.get()["ui_language"], "en": EN, "icons": ICONS}
                body = "window.I18N = " + json.dumps(data, ensure_ascii=False) + ";\n"
                self._send(200, body.encode("utf-8"), "text/javascript; charset=utf-8")
            elif parsed.path == "/api/config":
                self._json({"config": self.store.get()})
            elif parsed.path == "/api/catalog":
                self._json({
                    "languages": [{"code": code, "short": info.short, "name": info.name, "english": info.english}
                                  for code, info in LANGUAGE_INFO.items()],
                    "ready": local_pipeline.ready_languages(),
                    "installed": local_pipeline.installed_engines(),
                    "engines": {layer: [{"id": key, "name": engine.name, "about": engine.about}
                                        for key, engine in options.items()] for layer, options in ENGINES.items()},
                    "voices": NEUTTS_VOICES,
                    "openvoice": openvoice.ready_languages(self.store.get()),
                })
            elif parsed.path == "/api/hex/models":
                try:
                    self._json({"models": hex.models()})
                except hex.HexError as exc:
                    raise ApiError(f"No se pudo usar Hex: {exc}", 502, "engine_error") from exc
            else:
                self._error_json(404, "ruta no encontrada", "not_found")
        except ApiError as exc:
            self._error_json(exc.status, str(exc), exc.code)
        except Exception as exc:  # pragma: no cover - red de seguridad
            traceback.print_exc()
            self._error_json(500, "error interno del servicio", "internal")

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_PUT(self) -> None:  # noqa: N802
        parsed = self._url()
        try:
            self._check_host()
            if parsed.path == "/api/config":
                patch = self._read_json()
                self._check_config_paths(patch)
                try:
                    updated = self.store.update(patch)
                except ValueError as exc:
                    raise ApiError(str(exc)) from exc
                self._json({"config": updated})
            else:
                self._error_json(404, "ruta no encontrada", "not_found")
        except ApiError as exc:
            self._error_json(exc.status, str(exc), exc.code)
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            self._error_json(500, "error interno del servicio", "internal")

    def do_POST(self) -> None:  # noqa: N802
        parsed = self._url()
        try:
            self._check_host()
            routes = {
                "/api/translate": self._post_translate,
                "/api/tts": self._post_tts,
                "/api/voice-clone": self._post_voice_clone,
                "/api/asr": self._post_asr,
                "/api/s2st": self._post_s2st,
                "/api/conversation/turn": self._post_turn,
            }
            handler = routes.get(parsed.path)
            if handler is None:
                self._error_json(404, "ruta no encontrada", "not_found")
                return
            handler()
        except ApiError as exc:
            self._error_json(exc.status, str(exc), exc.code)
        except local_pipeline.LocalPipelineError as exc:
            self._error_json(502, str(exc), "engine_error")
        except ValueError as exc:
            self._error_json(400, str(exc), "bad_request")
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            self._error_json(500, "error interno del servicio", "internal")

    # -- static ---------------------------------------------------------------

    def _serve_static(self, relative: str) -> None:
        root = self.static_dir.resolve()
        try:
            target = (root / relative).resolve()
            target.relative_to(root)
        except (ValueError, OSError) as exc:
            raise ApiError("ruta no permitida", 403, "forbidden") from exc
        if not target.is_file():
            raise ApiError("archivo no encontrado", 404, "not_found")
        content_type = CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
        self._send(200, target.read_bytes(), content_type)

    # -- endpoints ------------------------------------------------------------

    @staticmethod
    def _text(payload: dict[str, Any], message: str) -> str:
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ApiError(message)
        return text

    def _send_wav(self, audio: bytes, started: float) -> None:
        self._send(200, audio, "audio/wav", headers={
            "X-Latency-Ms": str(round((time.monotonic() - started) * 1000))})

    def _post_translate(self) -> None:
        payload = self._read_json()
        text = self._text(payload, "escribe un texto para traducir")
        cfg = self.store.get()
        started = time.monotonic()
        translated, engine = local_pipeline.get_default_pipeline().translate(
            text, source_lang=str(payload.get("source_lang") or cfg["language_a"]),
            target_lang=str(payload.get("target_lang") or cfg["language_b"]), cfg=cfg)
        self._json({"translated_text": translated, "engine": engine,
                    "latency_ms": round((time.monotonic() - started) * 1000)})

    def _post_tts(self) -> None:
        payload = self._read_json()
        text = self._text(payload, "escribe un texto para generar la voz")
        cfg = self.store.get()
        started = time.monotonic()
        audio, _engine = local_pipeline.get_default_pipeline().synthesize(
            text, language=str(payload.get("target_lang") or cfg["language_b"]), cfg=cfg)
        self._send_wav(audio, started)

    def _post_voice_clone(self) -> None:
        """Lee un texto con la voz de la grabación de Ajustes, con OpenVoice."""
        payload = self._read_json()
        text = self._text(payload, "escribe un texto para generar la voz")
        started = time.monotonic()
        audio = openvoice.clone(
            text, cfg=self.store.get(), voices=self.store.path.parent / "voices",
            target=str(payload.get("target_lang") or ""), speed=payload.get("speed", 1.0))
        self._send_wav(audio, started)

    def _post_asr(self) -> None:
        audio = self._read_body(MAX_AUDIO_BODY)
        cfg = self.store.get()
        started = time.monotonic()
        text = local_pipeline.get_default_pipeline().transcribe(
            audio, language=self._query_one("language", cfg["language_a"]), cfg=cfg)
        self._json({"text": text, "latency_ms": round((time.monotonic() - started) * 1000)})

    def _post_s2st(self) -> None:
        audio = self._read_body(MAX_AUDIO_BODY)
        cfg = self.store.get()
        turn = local_pipeline.get_default_pipeline().converse(
            audio, source_lang=self._query_one("source_lang", cfg["language_a"]),
            target_lang=self._query_one("target_lang", cfg["language_b"]), cfg=cfg,
            timeout=local_pipeline.FILE_TIMEOUT)
        self._json_turn(turn)

    def _post_turn(self) -> None:
        audio = self._read_body(MAX_AUDIO_BODY)
        cfg = self.store.get()
        languages = [cfg["language_a"], cfg["language_b"]]
        direction = self._query_one("direction", "a2b")
        if direction not in ("a2b", "b2a"):
            raise ApiError("direction debe ser 'a2b' o 'b2a'")
        source, target = languages if direction == "a2b" else reversed(languages)
        self._json_turn(local_pipeline.get_default_pipeline().converse(
            audio, source_lang=source, target_lang=target, cfg=cfg))

    def _json_turn(self, turn: local_pipeline.LocalTurn) -> None:
        self._json({
            "audio_base64": base64.b64encode(turn.audio).decode("ascii"),
            "source_text": turn.source_text,
            "translated_text": turn.translated_text,
            "engines": turn.engines,
            "latency_ms": turn.latency_ms,
            "warnings": turn.warnings,
        })
