"""Ajustes, API del servicio y línea de comandos, con un motor simulado."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from seamless_driver import cli  # noqa: E402
from seamless_driver.audio.bridge import pcm16_to_wav  # noqa: E402
from seamless_driver.core.config import DEFAULT_CONFIG, ConfigStore, validate_config  # noqa: E402
from seamless_driver.engines import local  # noqa: E402
from seamless_driver.web import daemon  # noqa: E402

WAV = pcm16_to_wav(b"\0\1" * 160)


class FakePipeline:
    def __init__(self):
        self.calls: list[tuple] = []
        self.error = ""

    def _call(self, *call):
        self.calls.append(call)
        if self.error:
            raise local.LocalPipelineError(self.error)

    def transcribe(self, audio, *, language, cfg):
        self._call("transcribe", audio, language)
        return "Hola mundo"

    def translate(self, text, *, source_lang, target_lang, cfg):
        self._call("translate", text, source_lang, target_lang)
        return f"{target_lang}<{text}>", "Opus-MT"

    def synthesize(self, text, *, language, cfg):
        self._call("synthesize", text, language)
        return WAV, "Piper"

    def converse(self, audio, *, source_lang, target_lang, cfg, clone=False, timeout=0):
        self._call("converse", source_lang, target_lang, clone)
        return local.LocalTurn(WAV, "Hola", "Hello", 12, "Parakeet v3 · Opus-MT · Piper")


class ConfigTests(unittest.TestCase):
    def test_config_roundtrip_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            store = ConfigStore(path)
            updated = store.update({"language_a": "ENG", "asr_engine": "whisper-turbo", "subtitles": "false",
                                    "vocabulary": " Gufo, Seamless "})
            self.assertEqual(updated["language_a"], "eng")
            self.assertFalse(updated["subtitles"])
            self.assertEqual(ConfigStore(path).get()["asr_engine"], "whisper-turbo")
            for bad in ({"language_a": "12"}, {"mt_engine": "magia"}, {"asr_engine": "piper"},
                        {"vad_threshold": 0}, {"min_utterance_ms": 5000, "max_utterance_ms": 1000},
                        {"overlap": "nunca"}, {"desconocida": 1}):
                with self.assertRaises(ValueError, msg=str(bad)):
                    store.update(bad)

    def test_settings_of_the_previous_version_are_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({
                "base_url": "http://127.0.0.1:8081", "endpoints": {"asr": {"url": "x"}}, "pipeline": "s2st",
                "speaker_a": 3, "fallback": True, "language_b": "fra", "vad_threshold": 0.03}), encoding="utf-8")
            cfg = ConfigStore(path).get()
            self.assertEqual((cfg["language_b"], cfg["vad_threshold"]), ("fra", 0.03))
            self.assertEqual(set(cfg), set(DEFAULT_CONFIG))

    def test_corrupt_config_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text("{no es json", encoding="utf-8")
            self.assertEqual(ConfigStore(path).get()["language_a"], "spa")
        self.assertEqual(validate_config({"language_a": "fra"})["language_b"], "eng")


class ApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = FakePipeline()
        patch = mock.patch.object(local, "get_default_pipeline", return_value=self.engine)
        patch.start()
        self.addCleanup(patch.stop)
        self.server = daemon.create_server(
            "127.0.0.1", 0, store=ConfigStore(Path(tmp.name) / "config.json"), bridge=mock.Mock())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, *, method="GET", payload=None, raw=None):
        data = json.dumps(payload).encode() if payload is not None else raw
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.server.server_port}{path}", data=data, method=method,
            headers={"Content-Type": "application/json" if payload is not None else "audio/wav"})
        try:
            with urllib.request.urlopen(request, timeout=5) as reply:
                return reply.status, reply.headers, reply.read()
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, exc.headers, exc.read()

    def json(self, *args, **kwargs):
        status, _headers, body = self.call(*args, **kwargs)
        return status, json.loads(body)

    def test_index_config_and_catalog(self):
        status, headers, body = self.call("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Seamless Driver", body)
        self.assertEqual(self.json("/api/config")[1]["config"]["language_a"], "spa")
        self.assertEqual(self.json("/api/config", method="PUT", payload={"tts_engine": "neutts"})[1]
                         ["config"]["tts_engine"], "neutts")
        status, body = self.json("/api/config", method="PUT", payload={"tts_engine": "xtts"})
        self.assertEqual(status, 400)
        self.assertIn("tts_engine", body["error"])
        status, body = self.json("/api/catalog")
        self.assertEqual(status, 200)
        self.assertEqual(set(body["engines"]), {"asr", "mt", "tts"})
        for gone in ("/api/endpoints", "/api/health", "/api/no-existe"):
            self.assertEqual(self.json(gone)[0], 404)

    def test_translate_tts_asr_and_speech(self):
        status, body = self.json("/api/translate", method="POST",
                                 payload={"text": "Hola", "source_lang": "spa", "target_lang": "eng"})
        self.assertEqual((status, body["translated_text"], body["engine"]), (200, "eng<Hola>", "Opus-MT"))
        self.assertEqual(self.json("/api/translate", method="POST", payload={"text": ""})[0], 400)
        status, headers, body = self.call("/api/tts", method="POST", payload={"text": "Hola", "target_lang": "spa"})
        self.assertEqual((status, body), (200, WAV))
        self.assertTrue(headers["X-Latency-Ms"].isdigit())
        status, body = self.json("/api/asr?language=spa", method="POST", raw=WAV)
        self.assertEqual((status, body["text"]), (200, "Hola mundo"))
        status, body = self.json("/api/s2st?source_lang=spa&target_lang=eng", method="POST", raw=WAV)
        self.assertEqual((status, body["translated_text"]), (200, "Hello"))
        self.assertEqual(base64.b64decode(body["audio_base64"]), WAV)

    def test_conversation_turn(self):
        status, body = self.json("/api/conversation/turn?direction=b2a", method="POST", raw=WAV)
        self.assertEqual((status, body["source_text"], body["latency_ms"]), (200, "Hola", 12))
        self.assertEqual(self.engine.calls[-1][1:3], ("eng", "spa"))
        self.assertEqual(self.json("/api/conversation/turn?direction=otra", method="POST", raw=WAV)[0], 400)
        self.engine.error = "Falta un modelo"
        status, body = self.json("/api/conversation/turn?direction=a2b", method="POST", raw=WAV)
        self.assertGreaterEqual(status, 400)
        self.assertIn("Falta un modelo", body["error"])

    def test_voice_reference_stays_in_the_config_folder(self):
        folder = self.server.store.path.parent
        # Una ruta ajena nueva se rechaza, y también el traversal fuera de la carpeta
        status, body = self.json("/api/config", method="PUT", payload={"voice_reference": "/etc/passwd"})
        self.assertEqual(status, 400)
        self.assertIn("voice_reference", body["error"])
        self.assertEqual(self.json("/api/config", method="PUT", payload={
            "voice_reference": f"{folder}/../../etc/passwd"})[0], 400)
        # La ruta fija de la carpeta de config se acepta
        fixed = str(folder / "voice-reference.wav")
        status, body = self.json("/api/config", method="PUT", payload={"voice_reference": fixed})
        self.assertEqual((status, body["config"]["voice_reference"]), (200, fixed))
        # Una ruta ajena ya guardada (CLI o config.json a mano) puede reenviarse:
        # las interfaces mandan la config completa en cada guardado y no debe romperse
        self.server.store.update({"voice_reference": "/otra/cosa.wav"})
        status, body = self.json("/api/config", method="PUT",
                                 payload={"voice_reference": "/otra/cosa.wav", "language_b": "fra"})
        self.assertEqual((status, body["config"]["language_b"]), (200, "fra"))


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors), \
                mock.patch.object(local, "get_default_pipeline", return_value=FakePipeline()):
            code = cli.main(["--config", str(self.path), *args])
        return code, output.getvalue(), errors.getvalue()

    def test_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.path = Path(tmp) / "config.json"
            self.assertIn("eng<Hola>", self.run_cli("translate", "Hola")[1])
            audio = Path(tmp) / "a.wav"
            audio.write_bytes(WAV)
            self.assertIn("Hola mundo", self.run_cli("transcribe", str(audio))[1])
            result = Path(tmp) / "b.wav"
            self.assertEqual(self.run_cli("speech", str(audio), "-o", str(result))[0], 0)
            self.assertEqual(result.read_bytes(), WAV)
            self.assertEqual(json.loads(self.run_cli("config", "mt_engine=argos")[1])["mt_engine"], "argos")
            self.assertNotEqual(self.run_cli("config", "mt_engine=nada")[0], 0)


if __name__ == "__main__":
    unittest.main()
