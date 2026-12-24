"""Pruebas del driver y del puente local de la app (sin red externa)."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import struct
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from seamless_driver.web import server as app_module  # noqa: E402
from seamless_driver.core.client import (  # noqa: E402
    ENDPOINT_PRESETS,
    ConfigStore,
    SeamlessDriver,
    SeamlessError,
    cli,
    detect_gufo,
    validate_config,
)


def make_wav(payload: bytes = b"\x00\x01" * 160) -> bytes:
    fmt = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(payload), b"WAVE",
                      b"fmt ", 16, 1, 1, 16000, 32000, 2, 16, b"data", len(payload))
    return fmt + payload


WAV = make_wav()
FAKE_LOCK = threading.Lock()
FAKE_STATE = {"calls": [], "fail_s2st": False, "s2st_error": (500, "S2ST caído")}


class FakeSeamlessHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # noqa: N802
        return

    def _json(self, payload, status=200):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _audio(self, raw=WAV, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            self._json({
                "status": "healthy",
                "model_loaded": True,
                "model_name": "seamless-m4t-v2-large",
                "version": "2.2.0",
                "modalities": ["S2ST", "S2TT", "T2ST", "T2TT", "ASR"],
            })
        elif self.path == "/v1/models":
            self._json({"object": "list", "data": [{"id": "seamless-m4t"}]})
        else:
            self._json({"detail": "not found"}, 404)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        content_type = self.headers.get("Content-Type", "")
        path = self.path
        with FAKE_LOCK:
            FAKE_STATE["calls"].append((path, content_type, body))
        if path == "/v1/translate":
            data = json.loads(body)
            self._json({
                "translated_text": f"EN<{data['text']}>",
                "source_lang": data["source_lang"],
                "target_lang": data["target_lang"],
            })
        elif path == "/v1/responses":
            data = json.loads(body)
            self._json({
                "output": [{
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": f"RESP<{data['input']}>"}],
                }]
            })
        elif path == "/v1/audio/transcriptions":
            self._json({"text": "Hola mundo", "language": "spa"})
        elif path == "/v1/audio/speech":
            self._audio(make_wav(b"\x02\x00" * 80))
        elif path == "/v1/audio/translations":
            if FAKE_STATE["fail_s2st"]:
                status, detail = FAKE_STATE["s2st_error"]
                self._json({"detail": detail}, status)
            else:
                self._audio(make_wav(b"\x03\x00" * 120))
        else:
            self._json({"detail": "not found"}, 404)


def start_server(handler_cls):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def http_json(url: str, *, method: str = "GET", payload=None, raw: bytes | None = None,
              headers: dict[str, str] | None = None):
    data = raw
    request_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, dict(exc.headers), exc.read()
        finally:
            exc.close()


class DriverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api, _ = start_server(FakeSeamlessHandler)
        cls.base_url = f"http://127.0.0.1:{cls.api.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.api.shutdown()
        cls.api.server_close()

    def setUp(self):
        with FAKE_LOCK:
            FAKE_STATE["calls"] = []
            FAKE_STATE["fail_s2st"] = False
            FAKE_STATE["s2st_error"] = (500, "S2ST caído")

    def test_health_and_models(self):
        driver = SeamlessDriver(self.base_url)
        self.assertEqual(driver.health()["status"], "healthy")
        self.assertEqual(driver.models()["data"][0]["id"], "seamless-m4t")

    def test_text_translation_and_responses(self):
        driver = SeamlessDriver(self.base_url)
        self.assertEqual(driver.translate_text("Hola", "spa", "eng"), "EN<Hola>")
        self.assertEqual(driver.translate_responses("Hola", "spa", "eng"), "RESP<Hola>")
        responses_call = FAKE_STATE["calls"][-1][2]
        self.assertIn(b"Translate from Spanish to English", responses_call)

    def test_audio_endpoints_use_multipart_fields(self):
        driver = SeamlessDriver(self.base_url)
        self.assertEqual(driver.transcribe(WAV, language="spa", filename="prueba.wav"), "Hola mundo")
        tts = driver.synthesize("Hola", target_lang="spa", speaker_id=4)
        self.assertTrue(tts.startswith(b"RIFF"))
        translated = driver.speech_translate(
            WAV, source_lang="spa", target_lang="eng", speaker_id=7, filename="voz.wav"
        )
        self.assertTrue(translated.startswith(b"RIFF"))
        calls = {path: (ctype, body) for path, ctype, body in FAKE_STATE["calls"]}
        self.assertIn("multipart/form-data", calls["/v1/audio/translations"][0])
        self.assertIn(b'name="source_lang"', calls["/v1/audio/translations"][1])
        self.assertIn(b"\r\n\r\nspa\r\n", calls["/v1/audio/translations"][1])
        self.assertIn(b'name="target_lang"', calls["/v1/audio/translations"][1])
        self.assertIn(b"\r\n\r\n7\r\n", calls["/v1/audio/translations"][1])
        self.assertIn(b'filename="voz.wav"', calls["/v1/audio/translations"][1])

    def test_converse_s2st_with_subtitles(self):
        driver = SeamlessDriver(self.base_url)
        result = driver.converse(
            WAV, source_lang="spa", target_lang="eng", speaker_id=2, subtitles=True, pipeline="s2st"
        )
        self.assertEqual(result.pipeline, "s2st")
        self.assertTrue(result.audio.startswith(b"RIFF"))
        self.assertEqual(result.source_text, "Hola mundo")
        self.assertEqual(result.translated_text, "EN<Hola mundo>")
        self.assertEqual(result.warnings, [])
        paths = [path for path, _, _ in FAKE_STATE["calls"]]
        self.assertIn("/v1/audio/translations", paths)
        self.assertIn("/v1/audio/transcriptions", paths)
        self.assertIn("/v1/translate", paths)

    def test_converse_s2st_without_subtitles_only_calls_s2st(self):
        driver = SeamlessDriver(self.base_url)
        result = driver.converse(
            WAV, source_lang="spa", target_lang="eng", subtitles=False, pipeline="s2st"
        )
        self.assertEqual(result.pipeline, "s2st")
        self.assertEqual(result.source_text, "")
        self.assertEqual([path for path, _, _ in FAKE_STATE["calls"]], ["/v1/audio/translations"])

    def test_converse_falls_back_to_cascade(self):
        with FAKE_LOCK:
            FAKE_STATE["fail_s2st"] = True
        driver = SeamlessDriver(self.base_url)
        result = driver.converse(
            WAV, source_lang="spa", target_lang="eng", subtitles=False, fallback=True, pipeline="s2st"
        )
        self.assertEqual(result.pipeline, "cascade")
        self.assertTrue(result.audio.startswith(b"RIFF"))
        self.assertEqual(result.source_text, "Hola mundo")
        self.assertEqual(result.translated_text, "EN<Hola mundo>")
        self.assertTrue(any("S2ST falló" in warning for warning in result.warnings))
        paths = [path for path, _, _ in FAKE_STATE["calls"]]
        self.assertEqual(
            paths,
            [
                "/v1/audio/translations",
                "/v1/audio/transcriptions",
                "/v1/translate",
                "/v1/audio/speech",
            ],
        )

    def test_converse_without_fallback_raises(self):
        with FAKE_LOCK:
            FAKE_STATE["fail_s2st"] = True
        driver = SeamlessDriver(self.base_url)
        with self.assertRaises(SeamlessError) as ctx:
            driver.converse(
                WAV, source_lang="spa", target_lang="eng", subtitles=False, fallback=False, pipeline="s2st"
            )
        self.assertEqual(ctx.exception.status, 500)
        self.assertIn("S2ST caído", str(ctx.exception))

    def test_http_error_and_connection_error(self):
        driver = SeamlessDriver(self.base_url)
        with self.assertRaises(SeamlessError):
            driver.translate_text("", "spa", "eng") if False else driver._json("GET", "/no-existe")
        dead = SeamlessDriver("http://127.0.0.1:1", timeout=1)
        with self.assertRaises(SeamlessError):
            dead.health()

    def test_transcribe_turn(self):
        driver = SeamlessDriver(self.base_url)
        source, translated = driver.transcribe_turn(
            WAV, source_lang="spa", target_lang="eng"
        )
        self.assertEqual(source, "Hola mundo")
        self.assertEqual(translated, "EN<Hola mundo>")


class ConfigTests(unittest.TestCase):
    def test_config_roundtrip_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            self.assertEqual(store.get()["language_a"], "spa")
            updated = store.update({
                "base_url": "http://127.0.0.1:9000/",
                "language_a": "ENG",
                "speaker_b": "12",
                "pipeline": "cascade",
                "subtitles": "false",
            })
            self.assertEqual(updated["base_url"], "http://127.0.0.1:9000")
            self.assertEqual(updated["language_a"], "eng")
            self.assertEqual(updated["speaker_b"], 12)
            self.assertFalse(updated["subtitles"])

            reloaded = ConfigStore(Path(tmp) / "config.json")
            self.assertEqual(reloaded.get()["pipeline"], "cascade")

            for bad in (
                {"base_url": "ftp://example.com"},
                {"language_a": "12"},
                {"pipeline": "magia"},
                {"speaker_a": 200},
                {"vad_threshold": 0},
                {"min_utterance_ms": 5000, "max_utterance_ms": 1000},
                {"desconocida": 1},
            ):
                with self.assertRaises(ValueError, msg=str(bad)):
                    store.update(bad)

    def test_corrupt_config_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text("{no es json", encoding="utf-8")
            store = ConfigStore(path)
            self.assertEqual(store.get()["base_url"], "http://127.0.0.1:8081")

    def test_validate_config_partial(self):
        cfg = validate_config({"language_a": "fra"})
        self.assertEqual(cfg["language_a"], "fra")
        self.assertEqual(cfg["language_b"], "eng")


class FakeGufoHandler(FakeSeamlessHandler):
    """Contrato observado en Gufo 0.44 y en tools/seamless_server."""

    calls: list = []

    def do_GET(self):  # noqa: N802
        self._json({"status": "ok"})

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        type(self).calls.append((self.path, self.headers.get("Authorization"), body))
        if self.path == "/v1/audio/speech-to-speech":
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("X-Text", "See%20you%2C%20Jos%C3%A9")
            self.send_header("Content-Length", str(len(WAV)))
            self.end_headers()
            self.wfile.write(WAV)
        elif self.path == "/v1/audio/transcriptions":
            self._json({"text": "Hasta luego, José"})
        elif self.path == "/v1/chat/completions":
            sent = json.loads(body)
            if sent["model"] == "strict" and {"chat_template_kwargs", "response_format"} & set(sent):
                self._json({"error": {"message": "campo desconocido"}}, 400)
            elif sent["model"] == "json":
                self._json({"choices": [{"message": {
                    "content": '{"translation": "See you, José"}'}}]})
            elif sent["model"] == "cortado":
                self._json({"choices": [{"message": {"content": '{"translation": "See'}}]})
            else:
                self._json({"choices": [{"message": {
                    "content": "<think>mmm</think>\nSee you, José"}}]})
        elif self.path == "/v1/audio/speech":
            voice = json.loads(body)["voice"]
            if ":" in voice:
                self._json({"error": {"message": "unsupported voice"}}, 400)
            else:
                self._audio()
        else:
            self._json({"error": {"message": "unknown endpoint"}}, 404)


class EndpointTests(unittest.TestCase):
    def setUp(self):
        FakeGufoHandler.calls = []
        self.server, _ = start_server(FakeGufoHandler)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def gufo(self, **changes):
        endpoints = {
            op: {**entry, "url": self.url} for op, entry in ENDPOINT_PRESETS["gufo"].items()
        }
        for op, values in changes.items():
            endpoints[op].update(values)
        return endpoints

    def test_gufo_s2st_uses_its_fields_and_returned_text(self):
        driver = SeamlessDriver("http://127.0.0.1:1", endpoints=self.gufo())
        result = driver.converse(
            WAV, source_lang="spa", target_lang="fra", speaker_id=7, pipeline="s2st"
        )
        self.assertEqual(result.source_text, "Hasta luego, José")
        self.assertEqual(result.translated_text, "See you, José")
        calls = {path: body for path, _, body in FakeGufoHandler.calls}
        s2st = calls["/v1/audio/speech-to-speech"]
        self.assertIn(b'name="language"\r\n\r\nfra\r\n', s2st)
        self.assertIn(b'name="speaker"\r\n\r\n7\r\n', s2st)
        self.assertNotIn(b"target_lang", s2st)
        self.assertNotIn("/v1/chat/completions", calls)

    def test_gufo_cascade_payloads(self):
        driver = SeamlessDriver("http://127.0.0.1:1", endpoints=self.gufo())
        result = driver.converse(WAV, source_lang="spa", target_lang="eng", pipeline="cascade")
        self.assertEqual(result.translated_text, "See you, José")
        calls = {path: body for path, _, body in FakeGufoHandler.calls}
        self.assertIn(b"seamless-m4t-v2", calls["/v1/audio/transcriptions"])
        self.assertEqual(json.loads(calls["/v1/audio/speech"]), {
            "model": "seamless-m4t-v2-tts", "input": "See you, José",
            "response_format": "wav", "voice": "same", "language": "eng",
        })

    def test_chat_reads_only_the_translation(self):
        driver = SeamlessDriver(self.url, endpoints=self.gufo(translate={"model": "json"}))
        self.assertEqual(driver.translate_text("Hasta luego", "spa", "eng"), "See you, José")
        sent = json.loads(FakeGufoHandler.calls[-1][2])
        self.assertEqual(sent["response_format"]["type"], "json_schema")
        with self.assertRaises(SeamlessError):
            SeamlessDriver(
                self.url, endpoints=self.gufo(translate={"model": "cortado"})
            ).translate_text("Hasta luego", "spa", "eng")

    def test_chat_retries_without_extra_fields(self):
        driver = SeamlessDriver(
            "http://127.0.0.1:1", endpoints=self.gufo(translate={"model": "strict"})
        )
        self.assertEqual(driver.translate_text("Hasta luego", "spa", "eng"), "See you, José")
        self.assertEqual(len(FakeGufoHandler.calls), 2)

    def test_openai_formats(self):
        driver = SeamlessDriver("http://127.0.0.1:1", endpoints=self.gufo(
            asr={"format": "openai"}, tts={"format": "openai", "voice": "nova"}))
        driver.transcribe(WAV, language="spa")
        driver.synthesize("Hola", target_lang="spa")
        self.assertIn(b'name="language"\r\n\r\nes\r\n', FakeGufoHandler.calls[0][2])
        speech = json.loads(FakeGufoHandler.calls[1][2])
        self.assertEqual(speech["voice"], "nova")
        self.assertNotIn("language", speech)

    def test_main_key_is_not_sent_to_other_servers(self):
        other = SeamlessDriver("http://127.0.0.1:1", api_key="principal", endpoints=self.gufo())
        other.transcribe(WAV)
        same = SeamlessDriver(self.url, api_key="principal", endpoints=self.gufo())
        same.transcribe(WAV)
        own = SeamlessDriver(
            "http://127.0.0.1:1", api_key="principal", endpoints=self.gufo(asr={"api_key": "propia"})
        )
        own.transcribe(WAV)
        self.assertEqual(
            [auth for _, auth, _ in FakeGufoHandler.calls],
            [None, "Bearer principal", "Bearer propia"],
        )

    def test_health_report_ignores_unused_main_server(self):
        report = SeamlessDriver("http://127.0.0.1:1", endpoints=self.gufo()).health_report()
        self.assertTrue(report["ok"])
        partial = SeamlessDriver(
            "http://127.0.0.1:1", timeout=2, endpoints=self.gufo(tts={"url": ""})
        ).health_report()
        self.assertFalse(partial["ok"])
        self.assertEqual([i["op"] for i in partial["endpoints"] if not i["ok"]], ["tts"])

    def test_detect_gufo_assigns_only_what_is_served(self):
        def serve(replies):
            class Handler(FakeSeamlessHandler):
                def do_GET(self):  # noqa: N802
                    self._json(replies.get(self.path, {}), 200 if self.path in replies else 404)
            server, _ = start_server(Handler)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            return server.server_port

        def models(*items):
            return {"/v1/models": {"data": list(items)}}

        llm = serve(models({"id": "gufo/qwen", "owned_by": "gufo"}, {"id": "local", "owned_by": "gufo"}))
        m4t = serve(models({"id": "seamless-m4t", "owned_by": "facebook"}))
        other_tts = serve(models({"id": "qwen3-tts", "capability": "audio_tts"}))
        found = detect_gufo([m4t, other_tts, llm, 1])
        self.assertEqual(found["detected"], ["translate"])
        self.assertEqual(found["endpoints"]["translate"]["url"], f"http://127.0.0.1:{llm}")
        self.assertEqual(found["endpoints"]["translate"]["model"], "local")
        self.assertEqual(found["endpoints"]["s2st"], ENDPOINT_PRESETS["seamless"]["s2st"])

        asr = serve(models({"id": "seamless-m4t-v2", "capability": "audio_asr"}))
        tts = serve(models({"id": "seamless-m4t-v2-tts", "capability": "audio_tts"}))
        s2st = serve({"/v1/languages": {"speech": ["eng"]}})
        found = detect_gufo([llm, asr, tts, s2st])
        self.assertEqual(set(found["detected"]), {"translate", "asr", "tts", "s2st"})
        self.assertNotIn("cascada", found["message"])
        self.assertIn("cascada", detect_gufo([llm, asr, tts])["message"])
        self.assertNotIn("cascada", detect_gufo([llm])["message"])
        validate_config({"endpoints": found["endpoints"]})
        self.assertEqual(detect_gufo([1])["detected"], [])

    def test_url_resolution(self):
        for url, expected in (
            ("", "http://base:1/v1/audio/speech"),
            ("/voz", "http://base:1/voz"),
            ("http://otro:2", "http://otro:2/v1/audio/speech"),
            ("http://otro:2/", "http://otro:2/v1/audio/speech"),
            ("https://otro/api/v1", "https://otro/api/v1/audio/speech"),
            ("http://otro:2/tts?x=1", "http://otro:2/tts?x=1"),
        ):
            driver = SeamlessDriver("http://base:1", endpoints={"tts": {"url": url}})
            self.assertEqual(driver._endpoint("tts")["url"], expected, url)

    def test_config_partial_update_validation_and_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"language_a": "fra"}), encoding="utf-8")
            store = ConfigStore(path)
            self.assertEqual(store.get()["endpoints"], ENDPOINT_PRESETS["seamless"])
            store.update({"endpoints": {"asr": {"url": self.url, "format": "gufo"}}})
            store.update({"endpoints": {"asr": {"model": "otro"}}})
            asr = ConfigStore(path).get()["endpoints"]["asr"]
            self.assertEqual((asr["url"], asr["format"], asr["model"]), (self.url, "gufo", "otro"))
            store.get()["endpoints"]["asr"]["model"] = "no debe filtrarse"
            self.assertEqual(store.get()["endpoints"]["asr"]["model"], "otro")
            for bad in (
                {"otra": {}}, {"asr": {"campo": 1}}, {"asr": {"format": "chat"}},
                {"tts": {"url": "ftp://x"}}, {"tts": {"url": "http://x:puerto"}}, [],
            ):
                with self.assertRaises(ValueError, msg=str(bad)):
                    store.update({"endpoints": bad})
            raw = json.loads(path.read_text(encoding="utf-8"))
            raw["endpoints"]["asr"]["format"] = "inventado"
            path.write_text(json.dumps(raw), encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()):
                recovered = ConfigStore(path).get()
            self.assertEqual(recovered["language_a"], "fra")
            self.assertEqual(recovered["endpoints"], ENDPOINT_PRESETS["seamless"])

    def test_cli_sets_nested_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            path = Path(tmp) / "config.json"
            self.assertEqual(cli([
                "--config", str(path), "config", "set",
                f"endpoints.tts.url={self.url}", "endpoints.tts.format=gufo",
            ]), 0)
            self.assertEqual(ConfigStore(path).get()["endpoints"]["tts"]["format"], "gufo")


class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api, _ = start_server(FakeSeamlessHandler)
        cls.base_url = f"http://127.0.0.1:{cls.api.server_port}"
        cls.tmp = tempfile.TemporaryDirectory()
        store = ConfigStore(Path(cls.tmp.name) / "config.json")
        store.update({"base_url": cls.base_url, "pipeline": "s2st"})
        cls.app_server = app_module.create_server("127.0.0.1", 0, store=store)
        cls.app_thread = threading.Thread(target=cls.app_server.serve_forever, daemon=True)
        cls.app_thread.start()
        cls.url = f"http://127.0.0.1:{cls.app_server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.app_server.shutdown()
        cls.app_server.server_close()
        cls.api.shutdown()
        cls.api.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        with FAKE_LOCK:
            FAKE_STATE["calls"] = []
            FAKE_STATE["fail_s2st"] = False

    def test_static_index_and_config(self):
        status, headers, body = http_json(f"{self.url}/")
        self.assertEqual(status, 200)
        self.assertIn(b"Seamless Driver", body)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        status, _, body = http_json(f"{self.url}/api/config")
        self.assertEqual(status, 200)
        config = json.loads(body)["config"]
        self.assertEqual(config["language_a"], "spa")

    def test_config_update_and_invalid_update(self):
        status, _, body = http_json(
            f"{self.url}/api/config",
            method="PUT",
            payload={"language_a": "fra", "language_b": "deu", "speaker_b": 9},
        )
        self.assertEqual(status, 200)
        cfg = json.loads(body)["config"]
        self.assertEqual(cfg["language_a"], "fra")
        self.assertEqual(cfg["speaker_b"], 9)
        status, _, body = http_json(
            f"{self.url}/api/config", method="PUT", payload={"pipeline": "rara"}
        )
        self.assertEqual(status, 400)
        self.assertIn("pipeline", json.loads(body)["error"])
        # restaurar para el resto de pruebas
        http_json(
            f"{self.url}/api/config",
            method="PUT",
            payload={"language_a": "spa", "language_b": "eng", "speaker_b": 1},
        )

    def test_health_get_and_post_override(self):
        status, _, body = http_json(f"{self.url}/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])
        status, _, body = http_json(
            f"{self.url}/api/health",
            method="POST",
            payload={"base_url": "http://127.0.0.1:1", "timeout_s": 5},
        )
        self.assertEqual(status, 502)
        data = json.loads(body)
        self.assertFalse(data["ok"])
        self.assertIn("No se pudo conectar", data["error"])

    def test_translate_tts_asr_s2st(self):
        status, _, body = http_json(
            f"{self.url}/api/translate",
            method="POST",
            payload={"text": "Hola", "source_lang": "spa", "target_lang": "eng"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["translated_text"], "EN<Hola>")

        status, _, body = http_json(
            f"{self.url}/api/translate",
            method="POST",
            payload={"text": "Hola", "endpoint": "responses"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["translated_text"], "RESP<Hola>")

        status, headers, body = http_json(
            f"{self.url}/api/tts",
            method="POST",
            payload={"text": "Hola", "target_lang": "spa", "speaker_id": 3},
        )
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith(b"RIFF"))
        self.assertIn("X-Latency-Ms", headers)

        status, _, body = http_json(
            f"{self.url}/api/asr?language=spa&filename=prueba.wav",
            method="POST",
            raw=WAV,
            headers={"Content-Type": "audio/wav"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["text"], "Hola mundo")

        status, headers, body = http_json(
            f"{self.url}/api/s2st?source_lang=spa&target_lang=eng&speaker_id=2",
            method="POST",
            raw=WAV,
            headers={"Content-Type": "audio/wav"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith(b"RIFF"))

    def test_conversation_turn_and_async_transcript(self):
        status, _, body = http_json(
            f"{self.url}/api/conversation/turn?direction=a2b",
            method="POST",
            raw=WAV,
            headers={"Content-Type": "audio/wav"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["pipeline"], "s2st")
        self.assertEqual(data["source_lang"], "spa")
        self.assertEqual(data["target_lang"], "eng")
        self.assertEqual(data["speaker_id"], 1)
        self.assertTrue(data["needs_transcript"])
        self.assertTrue(base64.b64decode(data["audio_base64"]).startswith(b"RIFF"))
        # el turno no debe esperar a subtítulos
        self.assertEqual([path for path, _, _ in FAKE_STATE["calls"]], ["/v1/audio/translations"])

        status, _, body = http_json(
            f"{self.url}/api/conversation/transcript?source_lang=spa&target_lang=eng",
            method="POST",
            raw=WAV,
            headers={"Content-Type": "audio/wav"},
        )
        self.assertEqual(status, 200)
        transcript = json.loads(body)
        self.assertEqual(transcript["source_text"], "Hola mundo")
        self.assertEqual(transcript["translated_text"], "EN<Hola mundo>")

        status, _, body = http_json(
            f"{self.url}/api/conversation/turn?direction=b2a",
            method="POST",
            raw=WAV,
            headers={"Content-Type": "audio/wav"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["source_lang"], "eng")
        self.assertEqual(data["target_lang"], "spa")
        self.assertEqual(data["speaker_id"], 0)

    def test_conversation_turn_fallback_and_errors(self):
        with FAKE_LOCK:
            FAKE_STATE["fail_s2st"] = True
        status, _, body = http_json(
            f"{self.url}/api/conversation/turn?direction=a2b",
            method="POST",
            raw=WAV,
            headers={"Content-Type": "audio/wav"},
        )
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["pipeline"], "cascade")
        self.assertFalse(data["needs_transcript"])
        self.assertEqual(data["translated_text"], "EN<Hola mundo>")
        self.assertTrue(data["warnings"])

        status, _, body = http_json(
            f"{self.url}/api/conversation/turn?direction=otra",
            method="POST",
            raw=WAV,
            headers={"Content-Type": "audio/wav"},
        )
        self.assertEqual(status, 400)
        status, _, body = http_json(
            f"{self.url}/api/translate", method="POST", payload={"text": ""}
        )
        self.assertEqual(status, 400)
        status, _, body = http_json(f"{self.url}/api/no-existe")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
