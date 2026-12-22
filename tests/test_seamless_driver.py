"""Pruebas del driver y del puente local de la app (sin red externa)."""

from __future__ import annotations

import base64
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
sys.path.insert(0, str(ROOT))

import app as app_module  # noqa: E402
from seamless_driver import (  # noqa: E402
    ConfigStore,
    SeamlessDriver,
    SeamlessError,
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
