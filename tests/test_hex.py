"""Hex como reconocedor opcional, contra un Hex de mentira con su misma API."""
import base64
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from seamless_driver import i18n  # noqa: E402
from seamless_driver.core.config import validate_config  # noqa: E402
from seamless_driver.engines import catalog, hex, local, local_worker  # noqa: E402
from seamless_driver.installers import models as installer  # noqa: E402

MODELS = [
    {"id": "sin_bajar", "name": "Sin bajar", "installed": False, "verified": False, "languages": ["*"]},
    {"id": "sin_comprobar", "name": "Sin comprobar", "installed": True, "verified": False, "languages": ["*"]},
    {"id": "solo_en", "name": "Solo inglés", "installed": True, "verified": True, "languages": ["en"]},
    {"id": "parakeet_v3", "name": "Parakeet v3", "installed": True, "verified": True, "languages": ["en", "es"]},
    {"id": "whisper", "name": "Whisper", "installed": True, "verified": True, "languages": ["*"]},
]
WAV = local_worker.pcm16_to_wav(b"\x10\x00" * 16000, 16000)

FAKE_HEX = '''#!{python}
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
assert sys.argv[1:] == ["service", "--embedded"]
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def answer(self, value):
        body = json.dumps(value).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def do_GET(self): self.answer({models})
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"])); self.answer({{"transcript": "del servicio", "durationMs": 1}})
server = HTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
print(json.dumps({{"type": "ready", "url": f"http://127.0.0.1:{{server.server_port}}", "token": "x",
                  "apiVersion": "{version}", "pid": 1}}), flush=True)
sys.stdin.read()
'''


class HexCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.data = self.home / "datos"
        patch = mock.patch.dict(os.environ, {
            "HEX_APPLICATION_SUPPORT_DIR": str(self.data), "PATH": str(self.home), "HOME": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)
        self.requests = []
        self.replies = []  # respuestas a /transcriptions; vacío: reconoce

    def open_hex(self, version="2"):
        case = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def answer(self, status, value):
                body = json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def handle_one(self, body=b""):
                url = urlsplit(self.path)
                if self.headers["Authorization"] != "Bearer clave":
                    return self.answer(401, None)
                if url.path == "/health":
                    return self.answer(200, {"apiVersion": version})
                if url.path == "/models":
                    return self.answer(200, MODELS)
                case.requests.append((parse_qs(url.query), self.headers["Content-Type"], body))
                return self.answer(*(case.replies.pop(0) if case.replies else (200, {"transcript": " hola ", "durationMs": 1})))

            def do_GET(self):
                self.handle_one()

            def do_POST(self):
                self.handle_one(self.rfile.read(int(self.headers["Content-Length"])))

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.publish(server.server_port, version)
        return server

    def publish(self, port, version="2"):
        self.data.mkdir(exist_ok=True)
        (self.data / "local-api.json").write_text(
            json.dumps({"port": port, "token": "clave", "apiVersion": version, "pid": 1}), encoding="utf-8")

    def install_hex(self, version="2"):
        self.data.mkdir(exist_ok=True)
        program = self.home / "hex"
        program.write_text(FAKE_HEX.format(python=sys.executable, models=MODELS, version=version), encoding="utf-8")
        program.chmod(program.stat().st_mode | stat.S_IXUSR)

    def client(self):
        client = hex.HexClient()
        self.addCleanup(client.close)
        return client


class DetectionTests(HexCase):
    def test_open_installed_or_absent(self):
        self.assertFalse(hex.available())
        with self.assertRaisesRegex(hex.HexError, "ni instalado"):
            self.client().models()
        self.install_hex()
        self.assertTrue(hex.available())
        (self.home / "hex").unlink()
        self.assertFalse(hex.available())
        self.open_hex()
        self.assertTrue(hex.available())

    def test_another_program_called_hex_is_ignored(self):
        self.install_hex()
        self.data.rmdir()
        self.assertFalse(hex.available())

    def test_only_downloaded_and_checked_models_are_offered(self):
        self.open_hex()
        self.assertEqual([model["id"] for model in hex.models()], ["solo_en", "parakeet_v3", "whisper"])


class ClientTests(HexCase):
    def test_open_app_gets_model_language_and_wav(self):
        self.open_hex()
        self.assertEqual(self.client().transcribe(WAV, "es", timeout=5), " hola ")
        self.assertEqual(self.requests, [({"model": ["parakeet_v3"], "language": ["es"]}, "audio/wav", WAV)])

    def test_model_order(self):
        self.open_hex()
        (self.data / "settings.json").write_text('{"transcription": {"model": "whisper"}}', encoding="utf-8")
        client = self.client()
        for language, wanted in (("es", ""), ("es", "parakeet_v3"), ("es", "solo_en"), ("no", "parakeet_v3")):
            client.transcribe(WAV, language, wanted, timeout=5)
        self.assertEqual([query["model"][0] for query, *_ in self.requests],
                         ["whisper", "parakeet_v3", "whisper", "whisper"])
        self.assertEqual(self.requests[-1][0]["language"], ["nb"])

    def test_closed_hex_starts_its_service_and_stops_it(self):
        self.install_hex()
        client = self.client()
        self.assertEqual(client.transcribe(WAV, "es", timeout=5), "del servicio")
        proc = client._proc
        client.transcribe(WAV, "es", timeout=5)
        self.assertIs(client._proc, proc)
        self.open_hex()  # al abrir la app se deja el servicio propio
        self.assertEqual(client.transcribe(WAV, "es", timeout=5), " hola ")
        self.assertIsNotNone(proc.poll())

    def test_leftover_discovery_file_does_not_block_the_service(self):
        server = self.open_hex()
        server.shutdown()
        server.server_close()
        self.install_hex()
        self.assertEqual(self.client().transcribe(WAV, "es", timeout=5), "del servicio")

    def test_incompatible_version(self):
        self.open_hex(version="3")
        with self.assertRaisesRegex(hex.HexError, "compatible"):
            self.client().transcribe(WAV, "es", timeout=5)
        (self.data / "local-api.json").unlink()
        self.install_hex(version="3")
        with self.assertRaisesRegex(hex.HexError, "compatible"):
            self.client().transcribe(WAV, "es", timeout=5)

    def test_program_that_is_not_hex(self):
        self.install_hex()
        (self.home / "hex").write_text("#!/bin/sh\necho hola\n", encoding="utf-8")
        with self.assertRaisesRegex(hex.HexError, "iniciar"):
            self.client().transcribe(WAV, "es", timeout=5)

    def test_busy_is_retried_and_is_not_a_failure(self):
        self.open_hex()
        client = self.client()
        self.replies = [(429, {"code": "queue-full"})]
        self.assertEqual(client.transcribe(WAV, "es", timeout=5), " hola ")
        self.replies = [(429, {"code": "queue-full"})] * 3
        with mock.patch.object(hex, "BUSY_WAIT", 0), self.assertRaises(hex.HexBusy):
            client.transcribe(WAV, "es", timeout=5)
        self.replies = []
        self.assertEqual(client.transcribe(WAV, "es", timeout=5), " hola ")

    def test_after_a_failure_it_is_left_alone_for_a_while(self):
        self.open_hex()
        client = self.client()
        self.replies = [(500, {"code": "transcription-failed"})]
        for _ in range(2):
            with self.assertRaisesRegex(hex.HexError, "transcription-failed"):
                client.transcribe(WAV, "es", timeout=5)
        self.assertEqual(len(self.requests), 1)
        client.forget_failure()
        self.assertEqual(client.transcribe(WAV, "es", timeout=5), " hola ")


class EngineTests(HexCase):
    PRESENT = {"parakeet", "opus/es-en", "opus/en-es", "piper/es_ES-sharvard-medium", "piper/en_US-lessac-medium"}

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(local, "present", return_value=self.PRESENT)
        patch.start()
        self.addCleanup(patch.stop)
        self.cfg = validate_config({"asr_engine": "hex", "hex_model": "whisper"})

    def request(self, **extra):
        return {"cmd": "transcribe", "audio_base64": base64.b64encode(WAV).decode(), **local.plan(
            self.cfg, "spa", "spa", ("asr",)), **extra}

    def worker(self):
        worker = local_worker.LocalWorker(Path("/no/existe"))
        self.addCleanup(worker.models.hex.close)
        return worker

    def test_plan(self):
        self.assertEqual(local.plan(self.cfg, "spa", "eng")["asr"], "parakeet")  # sin Hex
        self.assertNotIn("hex", local.installed_engines())
        self.install_hex()
        chosen = local.plan(self.cfg, "spa", "eng")
        self.assertEqual((chosen["asr"], chosen["asr_fallback"], chosen["hex_model"]), ("hex", "parakeet", "whisper"))
        self.assertIn("hex", local.installed_engines())
        self.assertTrue(local.engine_names(chosen).startswith("Hex · "))
        self.assertTrue(local.simultaneous_ready(self.cfg, "spa", "eng"))
        self.assertEqual(local.plan(validate_config({}), "spa", "eng")["asr"], "parakeet")

    def test_it_is_not_something_to_install(self):
        self.assertNotIn("hex", installer.ENGINES)
        self.assertEqual(installer.selection(["spa", "eng"], ["hex"]), [])
        self.assertIsNone(catalog.needed("asr", "hex", "es", "en"))

    def test_worker_uses_hex(self):
        self.open_hex()
        reply = self.worker().handle(self.request())
        self.assertEqual(reply["source_text"], "hola")
        self.assertNotIn("asr", reply)
        self.assertEqual(self.requests[0][0]["model"], ["whisper"])

    def test_worker_falls_back_and_says_why(self):
        self.open_hex()
        self.replies = [(500, {"code": "transcription-failed"})]
        worker = self.worker()
        with mock.patch.object(worker.models, "transcribe", return_value="hola") as own:
            reply = worker.handle(self.request())
        self.assertEqual(own.call_args.args[2], "parakeet")
        self.assertEqual((reply["source_text"], reply["asr"]), ("hola", "parakeet"))
        self.assertIn("transcription-failed", reply["asr_problem"])
        worker.models.hex.forget_failure()
        self.replies = [(500, None)]
        with self.assertRaisesRegex(local_worker.WorkerError, "No se pudo usar Hex"):
            worker.handle(self.request(asr_fallback=""))

    def test_warmup_loads_hex_and_frees_the_own_recognizer(self):
        self.open_hex()
        worker = self.worker()
        for keep in (True, False):
            worker.models._asr = {"parakeet": object()}
            with mock.patch.object(worker.models, "_piper"):
                worker.handle({**self.request(), "cmd": "warmup", "tts": "piper", "keep": keep})
            self.assertEqual(list(worker.models._asr), ["parakeet"] if keep else [])

    def test_turn_reports_the_engine_really_used(self):
        self.open_hex()
        pipeline = local.LocalPipeline()
        reply = {"ok": True, "source_text": "hola", "translated_text": "hello", "audio_base64": "AAAA",
                 "asr": "parakeet", "asr_problem": "no responde."}
        with mock.patch.object(pipeline, "_request", return_value=reply):
            turn = pipeline.converse(WAV, source_lang="spa", target_lang="eng", cfg=self.cfg)
        self.assertEqual(turn.warnings, ["No se pudo usar Hex: no responde."])
        self.assertTrue(turn.engines.startswith("Parakeet v3"))
        with mock.patch.object(i18n, "_", side_effect=lambda text, *values: i18n.EN[text].format(*values)):
            self.assertEqual(i18n.notice(turn.warnings[0]), "Hex could not be used: it is not responding.")


if __name__ == "__main__":
    unittest.main()
