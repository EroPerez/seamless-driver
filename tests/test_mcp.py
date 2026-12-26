"""Servidor MCP: protocolo, herramientas y medida con el puente real y motores de mentira."""
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from array import array
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from seamless_driver.audio.bridge import pcm16_to_wav  # noqa: E402
from seamless_driver.core.config import ConfigStore, validate_config  # noqa: E402
from seamless_driver.engines import local  # noqa: E402
from seamless_driver.engines.local import LocalTurn  # noqa: E402
from seamless_driver.mcp import bench, server, tools  # noqa: E402
from seamless_driver.web import daemon  # noqa: E402

META = {server.VERSION_KEY: server.MODERN}


def tone(seconds: float, level: float = 0.2, rate: int = 16000) -> bytes:
    return array("h", (int(level * 32767 * math.sin(n * 0.2)) for n in range(int(seconds * rate)))).tobytes()


def silence(seconds: float) -> bytes:
    return bytes(int(seconds * 16000) * 2)


def quiet(_message: str) -> None:
    pass


class FakePipeline:
    """Tarda 0,1 s en dar medio segundo de voz."""

    pid = None

    def __init__(self):
        self.warmed = []

    def check(self, cfg):
        pass

    def close(self):
        pass

    def warmup(self, cfg):
        self.warmed.append(cfg)

    def converse(self, audio, *, clone, on_audio=None, **_options):
        time.sleep(0.1)
        voice = pcm16_to_wav(tone(0.5))
        if on_audio is not None:
            on_audio(voice)
        return LocalTurn(b"" if on_audio else voice, "hola a todos", "hello everyone", 100, "Falso")

    def synthesize(self, text, *, language, cfg):
        return pcm16_to_wav(tone(0.8, rate=22050), 22050), "Falso"


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.toolbox = mock.Mock()
        self.output = io.BytesIO()

    def talk(self, *messages):
        """Respuestas del servidor a unos mensajes; al acabar, el cliente cierra."""
        raw = b"\n".join(m if isinstance(m, bytes) else json.dumps({"jsonrpc": "2.0", **m}).encode() for m in messages)
        server.Server(self.toolbox, self.output).serve(io.BytesIO(raw))
        return [json.loads(line) for line in self.output.getvalue().splitlines()]

    def test_older_clients_start_with_initialize(self):
        replies = self.talk(
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "initialize", "params": {"protocolVersion": "1900-01-01"}},
            {"id": 3, "method": "ping"},
            {"id": 4, "method": "tools/list"})
        self.assertEqual([reply["id"] for reply in replies], [1, 2, 3, 4])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(replies[1]["result"]["protocolVersion"], server.LEGACY[0])
        self.assertEqual(replies[2]["result"], {})
        self.assertEqual(replies[3]["result"], {"tools": tools.TOOLS})
        self.toolbox.close.assert_called_once()

    def test_current_clients_need_no_greeting(self):
        found, listed, wrong = self.talk(
            {"id": 1, "method": "server/discover", "params": {"_meta": META}},
            {"id": 2, "method": "tools/list", "params": {"_meta": META}},
            {"id": 3, "method": "tools/list", "params": {"_meta": {server.VERSION_KEY: "2099-01-01"}}})
        self.assertEqual(found["result"]["supportedVersions"], [server.MODERN])
        for reply in (found, listed):
            self.assertEqual(reply["result"]["resultType"], "complete")
            self.assertIn("ttlMs", reply["result"])
        self.assertEqual(wrong["error"]["code"], -32022)
        self.assertEqual(wrong["error"]["data"], {"supported": [server.MODERN], "requested": "2099-01-01"})

    def test_bad_messages_do_not_stop_the_server(self):
        replies = self.talk(b"{", b"[]", {"id": 1, "method": "nada"},
                            {"id": 2, "method": "tools/call", "params": {"name": "borrar"}},
                            {"id": 3, "method": "tools/list", "params": [1]}, {"id": 4, "method": "ping"})
        self.assertEqual([reply.get("error", {}).get("code") for reply in replies],
                         [-32700, -32600, -32601, -32602, -32602, None])

    def test_tool_results_errors_and_progress(self):
        def call(name, arguments, *, cancel, progress):
            progress("uno")
            progress("uno")
            if name == "get_status":
                return {"ok": "sí"}
            raise tools.ToolError("no se puede") if name == "measure" else KeyError("fallo")

        self.toolbox.call.side_effect = call
        # serve() cancela lo pendiente al cerrarse la entrada: aquí se espera a cada respuesta.
        target = server.Server(self.toolbox, self.output)
        for number, name in enumerate(("get_status", "measure", "get_call_stats")):
            meta = {"progressToken": "p"} if not number else {}
            target._receive(json.dumps({"id": number, "method": "tools/call",
                                        "params": {"name": name, "_meta": meta}}).encode())
        with mock.patch.object(server.traceback, "print_exc"):
            target._jobs.shutdown(wait=True)
        note, good, bad, broken = [json.loads(line) for line in self.output.getvalue().splitlines()]
        self.assertEqual(note["params"], {"progressToken": "p", "progress": 1, "message": "uno"})
        self.assertEqual(good["result"]["structuredContent"], {"ok": "sí"})
        self.assertEqual(json.loads(good["result"]["content"][0]["text"]), {"ok": "sí"})
        self.assertEqual((bad["result"]["isError"], bad["result"]["content"][0]["text"]), (True, "no se puede"))
        self.assertTrue(broken["result"]["isError"])

    def test_a_cancelled_call_stops_and_gets_no_reply(self):
        def call(_name, _arguments, *, cancel, progress):
            self.assertTrue(cancel.wait(5))
            raise tools.ToolError("cancelada")

        self.toolbox.call.side_effect = call
        replies = self.talk({"id": 7, "method": "tools/call", "params": {"name": "measure"}},
                            {"method": "notifications/cancelled", "params": {"requestId": 7}},
                            {"id": 8, "method": "ping"})
        self.assertEqual([reply["id"] for reply in replies], [8])

    def test_prompt(self):
        listed, got, wrong = self.talk(
            {"id": 1, "method": "prompts/list"},
            {"id": 2, "method": "prompts/get", "params": {"name": "optimizar", "arguments": {"prioridad": "rapidez"}}},
            {"id": 3, "method": "prompts/get", "params": {"name": "otra"}})
        self.assertEqual(listed["result"]["prompts"][0]["name"], "optimizar")
        self.assertIn("rapidez", got["result"]["messages"][0]["content"]["text"])
        self.assertEqual(wrong["error"]["code"], -32602)

    def test_runs_as_a_file_and_keeps_stdout_for_the_protocol(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [sys.executable, server.__file__, "--config", str(Path(tmp) / "config.json")], timeout=20,
                input=b'{"jsonrpc":"2.0","id":1,"method":"server/discover"}\n', capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["id"], 1)


class BenchTests(unittest.TestCase):
    def measure(self, cfg, sides="a"):
        sample = bench.Sample(pcm16_to_wav(silence(0.3) + tone(1.0)), "Hola a todos.")
        return bench.measure(FakePipeline(), validate_config(cfg), {side: sample for side in sides},
                             cancel=threading.Event())

    def test_measures_the_real_bridge(self):
        result = self.measure({"stream_silence_ms": 200}, "ab")
        for side in "ab":
            found = result["sides"][side]
            # 1 s de voz, 0,2 s de pausa y 0,1 s de motor.
            self.assertGreaterEqual(found["first_voice_s"], 1.25)
            self.assertLess(found["first_voice_s"], 2.5)
            self.assertAlmostEqual(found["end_lag_s"], found["first_voice_s"] - 0.5, delta=0.03)
            self.assertEqual((found["recognition_error_pct"], found["turns"], found["gaps_s"]), (0, 1, 0))
            self.assertEqual((found["engines"], found["errors"]), (["Falso"], []))

    def test_settings_change_the_measure(self):
        fast = self.measure({"stream_silence_ms": 200})["sides"]["a"]["first_voice_s"]
        slow = self.measure({"streaming": False, "silence_ms": 1500})["sides"]["a"]["first_voice_s"]
        self.assertGreater(slow, fast + 0.8)

    def test_a_threshold_above_the_voice_hears_nothing(self):
        found = self.measure({"vad_threshold": 0.5})["sides"]["a"]
        self.assertEqual((found["first_voice_s"], found["recognition_error_pct"], found["turns"]), (None, 100, 0))

    def test_cancel(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(bench.Cancelled):
            bench.measure(FakePipeline(), validate_config({}), {}, cancel=cancel)

    def test_gaps_are_the_silence_between_pieces(self):
        found = bench._timing([(10.0, 1.0), (10.5, 1.0), (13.0, 0.5)], began=8.0, ended=12.0)
        self.assertEqual(found, {"first_voice_s": 2.0, "end_lag_s": 1.5, "gaps_s": 1.0, "longest_gap_s": 1.0})

    def test_recognition_error(self):
        self.assertEqual(bench.recognition_error("Hola, a todos.", "hola a todos", "spa"), 0)
        self.assertEqual(bench.recognition_error("uno dos tres cuatro", "uno tres cuatro", "spa"), 25)
        self.assertEqual(bench.recognition_error("uno", "", "spa"), 100)
        self.assertEqual(bench.recognition_error("今日は晴れ", "今日は雨れ", "jpn"), 20)

    def test_recordings_are_converted_to_16k_mono(self):
        for rate, channels in ((48000, 2), (22050, 1), (8000, 1), (16000, 1)):
            mono = array("h", tone(0.5, rate=rate))
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as wav:
                wav.setnchannels(channels)
                wav.setsampwidth(2)
                wav.setframerate(rate)
                wav.writeframes(array("h", (value for value in mono for _ in range(channels))).tobytes())
            out = bench.to_16k(buffer.getvalue())
            self.assertAlmostEqual(bench._seconds(out), 0.5, places=2)
            level = bench.pcm16_rms(bench._pcm(out))
            self.assertAlmostEqual(level, bench.pcm16_rms(mono.tobytes()), delta=0.02)
        with self.assertRaises(bench.BenchError):
            bench.to_16k(b"nada")

    def test_microphone_levels(self):
        found = bench.microphone_levels(pcm16_to_wav(tone(2, 0.002) + tone(4, 0.1)))
        self.assertTrue(found["clear_speech"])
        self.assertLess(found["noise_rms"], found["suggested_vad_threshold"])
        self.assertLess(found["suggested_vad_threshold"], found["speech_rms"])
        self.assertIsNone(bench.microphone_levels(pcm16_to_wav(tone(4, 0.05)))["suggested_vad_threshold"])

    def test_record_uses_the_capture_command_and_does_not_hang(self):
        loop = "import sys\nwhile True: sys.stdout.buffer.write(b'\\1\\0' * 320)"
        with mock.patch.object(bench.capture, "capture_command", return_value=[sys.executable, "-c", loop]):
            self.assertEqual(bench._seconds(bench.record("micro", 5, threading.Event())), 5)
        cancel = threading.Event()
        threading.Timer(0.3, cancel.set).start()
        stuck = [sys.executable, "-c", "import time; time.sleep(60)"]
        with mock.patch.object(bench.capture, "capture_command", return_value=stuck):
            with self.assertRaises(bench.Cancelled):
                bench.record("micro", 5, cancel)


class ToolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = ConfigStore(Path(tmp.name) / "config.json")
        self.service = mock.Mock()
        self.service.request.return_value = None  # la app está cerrada
        self.toolbox = tools.Toolbox(self.store, self.service, FakePipeline())

    def call(self, name, **arguments):
        return self.toolbox.call(name, arguments, cancel=threading.Event(), progress=quiet)

    def test_published_limits_are_the_real_ones(self):
        for key, schema in tools.TUNABLE.items():
            good = schema.get("enum") or [schema[end] for end in ("minimum", "maximum") if end in schema]
            for value in good:
                # El mínimo no puede superar el máximo, que también se prueba.
                base = {"min_utterance_ms": 100, "max_utterance_ms": 30000}
                self.assertEqual(validate_config({**base, key: value})[key], value)
            if "minimum" in schema:
                for value in (schema["minimum"] / 2, schema["maximum"] * 2):
                    with self.assertRaises(ValueError):
                        validate_config({key: value})

    def test_apply_saves_and_can_be_undone(self):
        done = self.call("apply_settings", settings={"stream_silence_ms": 300, "simultaneous": True})
        self.assertEqual(done, {"applied": {"stream_silence_ms": 300, "simultaneous": True},
                                "undo": {"stream_silence_ms": 400, "simultaneous": False}, "restart_bridge": False})
        self.assertEqual(ConfigStore(self.store.path).get()["stream_silence_ms"], 300)
        self.call("apply_settings", settings=done["undo"])
        self.assertEqual(ConfigStore(self.store.path).get()["stream_silence_ms"], 400)

    def test_only_tuning_settings_can_change(self):
        for settings in ({"language_a": "fra"}, {"voice_reference": "/etc/passwd"}, {"stream_silence_ms": 5}, {}, [1]):
            with self.assertRaises(tools.ToolError):
                self.call("apply_settings", settings=settings)
        with self.assertRaises(tools.ToolError):
            self.call("measure", otra=1)
        self.assertFalse(self.store.path.exists())

    def test_apply_goes_through_the_running_app(self):
        httpd = daemon.create_server("127.0.0.1", 0, store=self.store, audio=mock.Mock(
            ensure_virtual_devices=lambda: {"ready": True}, list_devices=lambda: {}), bridge=mock.Mock(
            snapshot=lambda: {"running": True, "turns": []}))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.toolbox.service = tools.Service(httpd.server_port)
        done = self.call("apply_settings", settings={"stream_chunk_ms": 3000})
        self.assertTrue(done["restart_bridge"])
        self.assertEqual(self.store.get()["stream_chunk_ms"], 3000)  # el de la app, no solo el archivo
        for name, arguments in (("measure", {}), ("record_sample", {"text": "hola"})):
            with self.assertRaisesRegex(tools.ToolError, "puente está en marcha"):
                self.call(name, **arguments)

    def test_closed_app_is_not_an_error(self):
        with mock.patch.dict(os.environ, {"SEAMLESS_DRIVER_DAEMON_PORT": "1"}):
            self.assertIsNone(tools.Service().request("GET", "/api/state"))

    def test_status(self):
        with mock.patch.object(local, "present", return_value={"parakeet", "opus/es-en", "opus/en-es"}):
            found = self.call("get_status")
        self.assertEqual(found["engines"]["asr"]["parakeet"], "listo")
        self.assertEqual(found["engines"]["tts"]["piper"], "no instalado")
        self.assertEqual(found["samples"], ["builtin"])
        self.assertNotIn("voice_transcript", found["settings"])

    def test_call_stats_leave_out_what_was_said(self):
        turn = {"side": "a", "status": "done", "latency_ms": 500, "first_audio_queued_ms": 300, "pipeline": "Parakeet",
                "warnings": ["aviso"], "error": "", "source_text": "un secreto", "translated_text": "a secret"}
        failed = {**turn, "status": "error", "latency_ms": None, "error": "fallo", "warnings": []}
        failed.pop("first_audio_queued_ms")
        self.service.request.return_value = {"config": self.store.get(), "bridge": {
            "running": True, "turns": [turn, {**turn, "latency_ms": 700}, failed]}}
        found = self.call("get_call_stats")
        side = found["sides"]["a"]
        self.assertEqual((side["turns"], side["failed"]), (3, 1))
        self.assertEqual(side["latency_ms"], {"median": 600, "max": 700, "count": 2})
        self.assertIsNone(found["sides"]["b"]["latency_ms"])
        self.assertNotIn("secret", json.dumps(found))

    def test_recording_is_used_and_its_text_stays_here(self):
        audio = pcm16_to_wav(silence(1) + tone(1))
        with mock.patch.object(bench, "record", return_value=audio), \
                mock.patch.object(tools.shutil, "which", return_value="/bin/true"):
            saved = self.call("record_sample", text="Hola a todos", seconds=5)
        self.assertTrue(saved["saved"])
        self.assertEqual(self.call("get_status")["samples"], ["recording", "builtin"])
        found = self.call("measure", settings={"stream_silence_ms": 200})
        self.assertEqual(found["changes"], {"stream_silence_ms": 200})
        self.assertEqual(found["sides"]["a"]["sample"], "recording")
        self.assertEqual(found["sides"]["a"]["recognition_error_pct"], 0)
        self.assertNotIn("heard", found["sides"]["a"])
        self.assertFalse(self.store.path.exists())  # medir no guarda nada
        self.store.update({"language_a": "eng", "language_b": "spa"})
        self.assertEqual(self.call("get_status")["samples"], ["builtin"])  # estaba en otro idioma

    def test_noise_is_not_saved_as_a_sample(self):
        with mock.patch.object(bench, "record", return_value=pcm16_to_wav(tone(5, 0.01))), \
                mock.patch.object(tools.shutil, "which", return_value="/bin/true"):
            self.assertFalse(self.call("record_sample", text="Hola", seconds=5)["saved"])
        with self.assertRaisesRegex(tools.ToolError, "recording"):
            self.call("measure", sample="recording")

    def test_builtin_voice_can_be_read_by_the_agent(self):
        found = self.call("measure", side="b", settings={"stream_silence_ms": 200})
        self.assertEqual(set(found["sides"]), {"b"})
        self.assertEqual(found["sides"]["b"]["translated"], "hello everyone")


if __name__ == "__main__":
    unittest.main()
