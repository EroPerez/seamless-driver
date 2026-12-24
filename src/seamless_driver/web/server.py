#!/usr/bin/env python3
"""Pequeña app local para configurar y usar el driver SeamlessM4T.

Sirve una interfaz web (sin dependencias externas) y expone un puente HTTP
local sobre la API SeamlessM4T:

    python3 app.py
    # abre http://127.0.0.1:8765

La app guarda su configuración en ~/.config/seamless-driver/config.json y
enruta el audio capturado por el navegador hacia /v1/audio/translations (S2ST)
para mantener una conversación de ida y vuelta entre dos idiomas.
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

import argparse
import base64
import json
import os
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from seamless_driver.paths import ROOT
from seamless_driver.i18n import EN, ICONS
from seamless_driver.core.client import (
    ENDPOINT_FORMATS,
    ENDPOINT_NAMES,
    ENDPOINT_PRESETS,
    FORMAT_NAMES,
    LANG_NAMES_ES,
    LANGUAGES,
    ConfigStore,
    SeamlessDriver,
    SeamlessError,
    TurnResult,
    detect_gufo,
    validate_config,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
MAX_JSON_BODY = 2 * 1024 * 1024
MAX_AUDIO_BODY = 40 * 1024 * 1024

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

    def _driver(self, config: dict[str, Any] | None = None) -> tuple[SeamlessDriver, dict[str, Any]]:
        cfg = config or self.store.get()
        return SeamlessDriver.from_config(cfg), cfg

    def _query_one(self, name: str, default: str) -> str:
        values = urllib.parse.parse_qs(self._url().query).get(name)
        return values[0] if values and values[0] else default

    # -- routing --------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        parsed = self._url()
        try:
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
            elif parsed.path == "/api/languages":
                self._json({"languages": LANGUAGES, "names_es": LANG_NAMES_ES})
            elif parsed.path == "/api/endpoints/gufo":
                self._json(detect_gufo())
            elif parsed.path == "/api/endpoints":
                self._json({
                    "functions": {
                        op: {
                            "name": ENDPOINT_NAMES[op],
                            "formats": {name: FORMAT_NAMES[name] for name in formats},
                            "paths": formats,
                        }
                        for op, formats in ENDPOINT_FORMATS.items()
                    },
                    "presets": {"seamless": ENDPOINT_PRESETS["seamless"]},
                })
            elif parsed.path == "/api/health":
                self._health()
            else:
                self._error_json(404, "ruta no encontrada", "not_found")
        except ApiError as exc:
            self._error_json(exc.status, str(exc), exc.code)
        except Exception as exc:  # pragma: no cover - red de seguridad
            traceback.print_exc()
            self._error_json(500, f"error interno: {exc}", "internal")

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_PUT(self) -> None:  # noqa: N802
        parsed = self._url()
        try:
            if parsed.path == "/api/config":
                patch = self._read_json()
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
            self._error_json(500, f"error interno: {exc}", "internal")

    def do_POST(self) -> None:  # noqa: N802
        parsed = self._url()
        try:
            routes = {
                "/api/translate": self._post_translate,
                "/api/tts": self._post_tts,
                "/api/asr": self._post_asr,
                "/api/s2st": self._post_s2st,
                "/api/conversation/turn": self._post_turn,
                "/api/conversation/transcript": self._post_transcript,
                "/api/health": self._post_health,
            }
            handler = routes.get(parsed.path)
            if handler is None:
                self._error_json(404, "ruta no encontrada", "not_found")
                return
            handler()
        except ApiError as exc:
            self._error_json(exc.status, str(exc), exc.code)
        except SeamlessError as exc:
            self._error_json(502, str(exc), "seamless_error")
        except ValueError as exc:
            self._error_json(400, str(exc), "bad_request")
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            self._error_json(500, f"error interno: {exc}", "internal")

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

    def _health(self, override: dict[str, Any] | None = None) -> None:
        cfg = self.store.get()
        if override:
            candidate = dict(cfg)
            for key in ("base_url", "timeout_s", "api_key", "endpoints"):
                if key in override:
                    candidate[key] = override[key]
            try:
                cfg = validate_config(candidate)
            except ValueError as exc:
                raise ApiError(str(exc)) from exc
        driver = SeamlessDriver.from_config(cfg)
        report = driver.health_report()
        self._json(report, 200 if report["ok"] else 502)

    def _post_health(self) -> None:
        override: dict[str, Any] = {}
        raw_length = self.headers.get("Content-Length")
        if raw_length and raw_length != "0":
            override = self._read_json()
        self._health(override or None)

    def _post_translate(self) -> None:
        payload = self._read_json()
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ApiError("escribe un texto para traducir")
        cfg = self.store.get()
        driver, _ = self._driver(cfg)
        source = str(payload.get("source_lang") or cfg["language_a"])
        target = str(payload.get("target_lang") or cfg["language_b"])
        endpoint = str(payload.get("endpoint") or "translate").strip().lower()
        if endpoint not in ("translate", "responses"):
            raise ApiError("endpoint debe ser 'translate' o 'responses'")
        started = time.monotonic()
        if endpoint == "responses":
            translated = driver.translate_responses(text, source, target)
        else:
            translated = driver.translate_text(text, source, target)
        self._json(
            {
                "translated_text": translated,
                "endpoint": endpoint,
                "source_lang": source,
                "target_lang": target,
                "latency_ms": round((time.monotonic() - started) * 1000),
            }
        )

    def _post_tts(self) -> None:
        payload = self._read_json()
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ApiError("escribe un texto para sintetizar")
        cfg = self.store.get()
        driver, _ = self._driver(cfg)
        target_lang = str(payload.get("target_lang") or cfg["language_b"])
        speaker_id = payload.get("speaker_id", cfg["speaker_b"])
        started = time.monotonic()
        audio = driver.synthesize(text, target_lang=target_lang, speaker_id=speaker_id)
        elapsed = round((time.monotonic() - started) * 1000)
        self._send(
            200,
            audio,
            "audio/wav",
            headers={
                "Content-Disposition": 'inline; filename="speech.wav"',
                "X-Latency-Ms": str(elapsed),
            },
        )

    def _post_asr(self) -> None:
        audio = self._read_body(MAX_AUDIO_BODY)
        cfg = self.store.get()
        driver, _ = self._driver(cfg)
        language = self._query_one("language", cfg["language_a"])
        filename = self._query_one("filename", "audio.wav")
        started = time.monotonic()
        text = driver.transcribe(audio, language=language, filename=filename)
        self._json(
            {
                "text": text,
                "language": language,
                "latency_ms": round((time.monotonic() - started) * 1000),
            }
        )

    def _post_s2st(self) -> None:
        audio = self._read_body(MAX_AUDIO_BODY)
        cfg = self.store.get()
        driver, _ = self._driver(cfg)
        source = self._query_one("source_lang", cfg["language_a"])
        target = self._query_one("target_lang", cfg["language_b"])
        speaker = self._query_one("speaker_id", str(cfg["speaker_b"]))
        filename = self._query_one("filename", "audio.wav")
        started = time.monotonic()
        translated = driver.speech_translate(
            audio,
            source_lang=source,
            target_lang=target,
            speaker_id=speaker,
            filename=filename,
        )
        elapsed = round((time.monotonic() - started) * 1000)
        self._send(
            200,
            translated,
            "audio/wav",
            headers={
                "Content-Disposition": 'inline; filename="translated.wav"',
                "X-Latency-Ms": str(elapsed),
            },
        )

    def _direction(self, cfg: dict[str, Any]) -> tuple[str, str, int, str]:
        direction = self._query_one("direction", "a2b").lower()
        if direction in ("a2b", "a", "ab"):
            return cfg["language_a"], cfg["language_b"], cfg["speaker_b"], "a2b"
        if direction in ("b2a", "b", "ba"):
            return cfg["language_b"], cfg["language_a"], cfg["speaker_a"], "b2a"
        raise ApiError("direction debe ser 'a2b' o 'b2a'")

    def _post_turn(self) -> None:
        audio = self._read_body(MAX_AUDIO_BODY)
        cfg = self.store.get()
        driver, _ = self._driver(cfg)
        source, target, speaker, direction = self._direction(cfg)
        started = time.monotonic()
        result: TurnResult = driver.converse(
            audio,
            source_lang=source,
            target_lang=target,
            speaker_id=speaker,
            filename="turno.wav",
            pipeline=cfg["pipeline"],
            fallback=bool(cfg["fallback"]),
            subtitles=False,
        )
        has_text = bool(result.source_text and result.translated_text)
        self._json(
            {
                "audio_base64": base64.b64encode(result.audio).decode("ascii"),
                "audio_mime": result.audio_mime,
                "source_text": result.source_text,
                "translated_text": result.translated_text,
                "pipeline": result.pipeline,
                "latency_ms": result.latency_ms or round((time.monotonic() - started) * 1000),
                "warnings": result.warnings,
                "source_lang": source,
                "target_lang": target,
                "speaker_id": speaker,
                "direction": direction,
                "needs_transcript": bool(cfg["subtitles"]) and not has_text,
            }
        )

    def _post_transcript(self) -> None:
        audio = self._read_body(MAX_AUDIO_BODY)
        cfg = self.store.get()
        driver, _ = self._driver(cfg)
        source = self._query_one("source_lang", cfg["language_a"])
        target = self._query_one("target_lang", cfg["language_b"])
        started = time.monotonic()
        source_text, translated_text = driver.transcribe_turn(
            audio,
            source_lang=source,
            target_lang=target,
            filename="turno.wav",
            # El S2ST de Gufo ya devuelve el texto traducido.
            translated_text=self._query_one("translated_text", ""),
        )
        self._json(
            {
                "source_text": source_text,
                "translated_text": translated_text,
                "source_lang": source,
                "target_lang": target,
                "latency_ms": round((time.monotonic() - started) * 1000),
            }
        )


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    store: ConfigStore | None = None,
    static_dir: Path | None = None,
) -> ThreadingHTTPServer:
    config_store = store or ConfigStore()
    server = ThreadingHTTPServer((host, port), SeamlessHandler)
    server.daemon_threads = True
    server.store = config_store  # type: ignore[attr-defined]
    server.static_dir = static_dir or STATIC_DIR  # type: ignore[attr-defined]
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="App local para configurar el driver SeamlessM4T y conversar por S2ST"
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("SEAMLESS_DRIVER_HOST", "127.0.0.1"),
        help="interfaz de escucha (por defecto 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("SEAMLESS_DRIVER_PORT", "8765")),
        help="puerto local de la app (por defecto 8765)",
    )
    parser.add_argument("--config", help="ruta alternativa de config.json")
    parser.add_argument("--url", help="cambia y guarda la URL base de SeamlessM4T")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="no abrir el navegador automáticamente",
    )
    args = parser.parse_args(argv)

    config_file = Path(args.config).expanduser() if args.config else None
    store = ConfigStore(config_file)
    if args.url:
        try:
            store.update({"base_url": args.url})
        except ValueError as exc:
            parser.error(str(exc))

    try:
        server = create_server(args.host, args.port, store=store)
    except OSError as exc:
        print(f"Error: no puedo abrir {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 1

    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{display_host}:{server.server_port}/"
    config = store.get()
    print(f"Seamless Driver en {url}")
    print(f"API SeamlessM4T: {config['base_url']}  ({config['language_a']} ↔ {config['language_b']})")
    print(f"Configuración: {store.path}")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("Aviso: la app no tiene autenticación; no la expongas en redes no confiables.")
    print("Pulsa Ctrl+C para detenerla.")

    if not args.no_browser:
        threading.Timer(0.45, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDeteniendo…")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
