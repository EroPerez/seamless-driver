"""Pruebas del puente de escritorio, dispositivos virtuales y daemon local."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from seamless_driver.web import daemon as daemon_module  # noqa: E402
from seamless_driver.audio.bridge import AudioBridge, PlaybackWorker, VadSegmenter, pcm16_rms, pcm16_to_wav  # noqa: E402
from seamless_driver.core.client import ConfigStore, validate_config  # noqa: E402
from seamless_driver.audio.devices import (  # noqa: E402
    CALL_SINK,
    MIC_SINK,
    MIC_SOURCE,
    VISIBLE_CALL_DESCRIPTION,
    VISIBLE_MIC_DESCRIPTION,
    VirtualAudioManager,
)

NBSP = "\u00a0"
SILENCE_FRAME = b"\x00\x00" * 320
LOUD_FRAME = b"\x00\x10" * 320  # amplitud 4096; RMS 0.125


def http_json(url: str, *, method: str = "GET", payload=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        finally:
            exc.close()


class VadAndPcmTests(unittest.TestCase):
    def test_pcm_rms_and_wav(self):
        self.assertEqual(pcm16_rms(b""), 0.0)
        self.assertEqual(pcm16_rms(SILENCE_FRAME), 0.0)
        self.assertAlmostEqual(pcm16_rms(b"\x00\x40" * 320), 0.5, places=3)
        wav = pcm16_to_wav(SILENCE_FRAME)
        with wave.open(io.BytesIO(wav), "rb") as reader:
            self.assertEqual(reader.getnchannels(), 1)
            self.assertEqual(reader.getsampwidth(), 2)
            self.assertEqual(reader.getframerate(), 16000)
            self.assertEqual(reader.getnframes(), 320)
            self.assertEqual(reader.readframes(320), SILENCE_FRAME)

    def test_vad_segments_with_preroll_and_silence(self):
        segmenter = VadSegmenter(
            threshold=0.018,
            silence_ms=100,
            min_utterance_ms=60,
            max_utterance_ms=2000,
            frame_ms=20,
            pre_roll_ms=100,
        )
        for _ in range(8):
            self.assertIsNone(segmenter.feed(SILENCE_FRAME, 0.0))
        self.assertFalse(segmenter.capturing)

        for _ in range(5):
            self.assertIsNone(segmenter.feed(LOUD_FRAME, 0.12))
        self.assertTrue(segmenter.capturing)

        utterance = None
        for index in range(5):
            utterance = segmenter.feed(SILENCE_FRAME, 0.0)
            if index < 4:
                self.assertIsNone(utterance)
        self.assertIsNotNone(utterance)
        # 4 frames de silencio de pre-roll + 5 frames de voz = 9 frames.
        self.assertEqual(len(utterance), 9 * len(LOUD_FRAME))
        self.assertFalse(segmenter.capturing)

    def test_vad_ignores_too_short_utterance(self):
        segmenter = VadSegmenter(
            threshold=0.018,
            silence_ms=60,
            min_utterance_ms=100,
            max_utterance_ms=2000,
            frame_ms=20,
            pre_roll_ms=20,
        )
        self.assertIsNone(segmenter.feed(LOUD_FRAME, 0.12))
        outputs = [segmenter.feed(SILENCE_FRAME, 0.0) for _ in range(4)]
        self.assertTrue(all(item is None for item in outputs))
        self.assertFalse(segmenter.capturing)

    def test_vad_cuts_at_max_utterance(self):
        segmenter = VadSegmenter(
            threshold=0.018,
            silence_ms=1000,
            min_utterance_ms=40,
            max_utterance_ms=100,
            frame_ms=20,
            pre_roll_ms=20,
        )
        result = None
        for _ in range(8):
            result = segmenter.feed(LOUD_FRAME, 0.12)
            if result:
                break
        self.assertIsNotNone(result)
        self.assertFalse(segmenter.capturing)


class FakePactl(VirtualAudioManager):
    """Simula la salida de pactl para probar la lógica sin tocar PipeWire."""

    def __init__(self, sinks=None, sources=None):
        super().__init__()
        self.sinks = dict(sinks or {})
        self.sources = dict(sources or {})
        self.modules: dict[int, dict[str, str]] = {}
        self._next_module = 100
        self.calls: list[tuple[str, ...]] = []

    def available(self) -> bool:  # noqa: D401
        return True

    def _pactl(self, *args: str, timeout: float = 8.0) -> str:
        self.calls.append(args)
        if args[:2] == ("list", "short") and len(args) == 3:
            if args[2] == "sinks":
                return "\n".join(
                    f"{index}\t{name}\tPipeWire\tfloat32le 2ch 48000Hz\tSUSPENDED"
                    for index, name in enumerate(self.sinks)
                )
            if args[2] == "sources":
                return "\n".join(
                    f"{index}\t{name}\tPipeWire\tfloat32le 2ch 48000Hz\tSUSPENDED"
                    for index, name in enumerate(self.sources)
                )
        if args[:2] == ("list", "sinks") and len(args) == 2:
            return "\n".join(
                f"Sink #{index}\n\tName: {name}\n\tDescription: {description}\n"
                for index, (name, description) in enumerate(self.sinks.items())
            )
        if args[:2] == ("list", "sources") and len(args) == 2:
            return "\n".join(
                f"Source #{index}\n\tName: {name}\n\tDescription: {description}\n"
                for index, (name, description) in enumerate(self.sources.items())
            )
        if args[:2] == ("list", "modules") and len(args) == 2:
            blocks = []
            for module_id, module in self.modules.items():
                blocks.append(
                    f"Module #{module_id}\n\tName: {module['name']}\n"
                    f"\tArgument: {module['argument']}\n"
                )
            return "\n".join(blocks)
        if args[0] == "load-module":
            name = args[1]
            module_id = self._next_module
            self._next_module += 1
            module = {"name": name, "argument": " ".join(args[2:])}
            self.modules[module_id] = module
            if name == "module-null-sink":
                values = {}
                for item in args[2:]:
                    if "=" in item:
                        key, value = item.split("=", 1)
                        values[key] = value
                sink_name = values["sink_name"]
                description = values.get("sink_properties", "").split(
                    "device.description=", 1
                )[-1]
                self.sinks[sink_name] = description
            elif name == "module-remap-source":
                source_name = ""
                description = ""
                for item in args[2:]:
                    if item.startswith("source_name="):
                        source_name = item.split("=", 1)[1]
                    if item.startswith("source_properties="):
                        description = item.split("device.description=", 1)[-1]
                self.sources[source_name] = description
            return str(module_id)
        if args[0] == "unload-module":
            module_id = int(args[1])
            module = self.modules.pop(module_id)
            if module["name"] == "module-null-sink":
                sink_name = ""
                for item in module["argument"].split():
                    if item.startswith("sink_name="):
                        sink_name = item.split("=", 1)[1]
                self.sinks.pop(sink_name, None)
            elif module["name"] == "module-remap-source":
                for item in module["argument"].split():
                    if item.startswith("source_name="):
                        self.sources.pop(item.split("=", 1)[1], None)
            return ""
        raise AssertionError(f"llamada inesperada a pactl: {args}")


class VirtualAudioTests(unittest.TestCase):
    def test_creates_devices_with_visible_names_and_cleans_up(self):
        manager = FakePactl(
            sinks={"alsa_output.pci.hdmi": "Altavoz HDMI"},
            sources={
                "alsa_input.pci.analog": "Micrófono analógico",
                "alsa_output.pci.hdmi.monitor": "Monitor de Altavoz HDMI",
            },
        )
        status = manager.virtual_status()
        self.assertFalse(status["ready"])
        self.assertIn(VISIBLE_CALL_DESCRIPTION, status["error"])
        self.assertIn(VISIBLE_MIC_DESCRIPTION, status["error"])

        created = manager.ensure_virtual_devices()
        self.assertTrue(created["ready"], created)
        self.assertEqual(created["loaded"], ["call_sink", "mic_sink", "mic_source"])
        self.assertEqual(created["error"], "")
        self.assertEqual(
            manager.sinks[CALL_SINK].replace(NBSP, " "), "Seamless Driver Call"
        )
        self.assertEqual(
            manager.sources[MIC_SOURCE].replace(NBSP, " "), "Seamless Driver Mic"
        )
        self.assertIn(MIC_SINK, manager.sinks)

        # Volver a pedirlo no duplica módulos ni toca los existentes.
        calls_before = len(manager.calls)
        again = manager.ensure_virtual_devices()
        self.assertTrue(again["ready"])
        self.assertEqual(again["loaded"], [])
        load_calls = [call for call in manager.calls[calls_before:] if call[0] == "load-module"]
        self.assertEqual(load_calls, [])

        devices = manager.list_devices()
        self.assertEqual(
            [item["name"] for item in devices["outputs"]], ["alsa_output.pci.hdmi"]
        )
        self.assertEqual(
            [item["name"] for item in devices["microphones"]],
            ["alsa_input.pci.analog"],
        )

        unloaded = manager.teardown()
        self.assertEqual(len(unloaded), 3)
        self.assertFalse(manager.virtual_status()["ready"])
        self.assertNotIn(CALL_SINK, manager.sinks)
        self.assertNotIn(MIC_SINK, manager.sinks)
        self.assertNotIn(MIC_SOURCE, manager.sources)

    def test_existing_devices_are_reused(self):
        manager = FakePactl(
            sinks={CALL_SINK: f"Seamless{NBSP}Driver{NBSP}Call", MIC_SINK: "feed"},
            sources={MIC_SOURCE: f"Seamless{NBSP}Driver{NBSP}Mic"},
        )
        status = manager.ensure_virtual_devices()
        self.assertTrue(status["ready"])
        self.assertEqual(status["loaded"], [])

    def test_teardown_ignores_unrelated_modules(self):
        manager = FakePactl()
        manager.ensure_virtual_devices()
        manager.modules[900] = {
            "name": "module-null-sink",
            "argument": "sink_name=otro_usuario sink_properties=device.description=Otro",
        }
        manager.sinks["otro_usuario"] = "Otro"
        unloaded = manager.teardown()
        self.assertEqual(len(unloaded), 3)
        self.assertIn(900, manager.modules)
        self.assertIn("otro_usuario", manager.sinks)


class FakeAudioForBridge:
    def mic_playback_device(self):
        return MIC_SINK

    def call_capture_source(self):
        return f"{CALL_SINK}.monitor"

    def ensure_virtual_devices(self):
        return {
            "ready": True,
            "call_sink": True,
            "mic_sink": True,
            "mic_source": True,
            "error": "",
            "loaded": [],
        }

    def list_devices(self):
        return {"microphones": [], "outputs": []}

    def teardown(self):
        return []


class FakeCaptureProc:
    instances: list["FakeCaptureProc"] = []

    def __init__(self, args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.returncode = None
        self.stdout = self
        FakeCaptureProc.instances.append(self)

    def read(self, _size):
        time.sleep(0.02)
        return b""

    def poll(self):
        return self.returncode

    def terminate(self):
        if self.returncode is None:
            self.returncode = -15

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = -15
        return self.returncode

    def kill(self):
        self.returncode = -9


class AudioBridgeTests(unittest.TestCase):
    def test_bridge_start_and_stop_manage_capture_processes(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "config.json")
            FakeCaptureProc.instances = []
            with mock.patch("seamless_driver.audio.bridge.shutil.which", return_value="/bin/true"), mock.patch(
                "seamless_driver.audio.bridge.subprocess.Popen", side_effect=FakeCaptureProc
            ), mock.patch("seamless_driver.audio.bridge.local_pipeline.get_default_pipeline") as local:
                bridge = AudioBridge(store, audio=FakeAudioForBridge())
                bridge.start()
                self.assertTrue(bridge.running)
                snapshot = bridge.snapshot()
                self.assertTrue(snapshot["running"])
                self.assertEqual(snapshot["status"], "running")
                self.assertEqual(set(snapshot["sides"]), {"a", "b"})
                # Espera breve para que los hilos lancen parec.
                deadline = time.monotonic() + 1.0
                while len(FakeCaptureProc.instances) < 2 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertGreaterEqual(len(FakeCaptureProc.instances), 2)
                bridge.stop()
                local.return_value.warmup.assert_called_once()
                self.assertFalse(bridge.running)
                stopped = bridge.snapshot()
                self.assertFalse(stopped["running"])
                self.assertEqual(stopped["status"], "stopped")
                for proc in FakeCaptureProc.instances:
                    self.assertIsNotNone(proc.returncode)

    def test_playback_worker_interrupt_discards_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            events: list[tuple[str, bool]] = []
            worker = PlaybackWorker(
                "a",
                device_provider=lambda: "@DEFAULT_SINK@",
                on_playing=lambda side, playing: events.append((side, playing)),
                on_error=lambda side, message: None,
                work_dir=Path(tmp),
            )
            worker.start()
            worker.enqueue(b"RIFF----")
            worker.interrupt()
            worker.stop()
            self.assertEqual(worker._proc, None)
            self.assertNotIn(True, [playing for _side, playing in events])


class BridgeConfigTests(unittest.TestCase):
    def test_new_desktop_config_keys_validate(self):
        cfg = validate_config(
            {
                "remote_vad_threshold": 0.05,
                "physical_mic": "alsa_input.test",
                "physical_output": "alsa_output.test",
            }
        )
        self.assertEqual(cfg["remote_vad_threshold"], 0.05)
        self.assertEqual(cfg["physical_mic"], "alsa_input.test")
        self.assertEqual(cfg["physical_output"], "alsa_output.test")
        with self.assertRaises(ValueError):
            validate_config({"remote_vad_threshold": 0})


class FakeBridge:
    def __init__(self):
        self.running = False
        self.actions: list[str] = []
        self.turns: list[dict] = []
        self.fail_start: str = ""

    def start(self):
        self.actions.append("start")
        if self.fail_start:
            raise daemon_module.AudioBridgeError(self.fail_start)
        self.running = True

    def stop(self):
        self.actions.append("stop")
        self.running = False

    def clear_turns(self):
        self.actions.append("clear")
        self.turns.clear()

    def snapshot(self):
        return {
            "running": self.running,
            "status": "running" if self.running else "stopped",
            "error": "",
            "levels": {"a": 0.0, "b": 0.0},
            "sides": {
                "a": {"state": "idle", "latency_ms": None, "error": ""},
                "b": {"state": "idle", "latency_ms": None, "error": ""},
            },
            "turns": list(self.turns),
            "next_turn_id": 1,
            "queued": 0,
            "uptime_s": 0,
        }


class FakeDaemonAudio:
    def __init__(self):
        self.ensured = 0
        self.devices = {
            "microphones": [{"name": "mic0", "description": "Micro de prueba"}],
            "outputs": [{"name": "sink0", "description": "Salida de prueba"}],
        }

    def ensure_virtual_devices(self):
        self.ensured += 1
        return {
            "ready": True,
            "call_sink": True,
            "mic_sink": True,
            "mic_source": True,
            "error": "",
            "loaded": [],
        }

    def virtual_status(self):
        return {
            "ready": True,
            "call_sink": True,
            "mic_sink": True,
            "mic_source": True,
            "error": "",
        }

    def list_devices(self):
        return self.devices

    def teardown(self):
        return []


class HealthHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # noqa: N802
        return

    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            body = json.dumps(
                {
                    "status": "healthy",
                    "model_loaded": True,
                    "model_name": "seamless-m4t-v2-large",
                    "version": "2.2.0",
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()


class DaemonApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.health_server = ThreadingHTTPServer(("127.0.0.1", 0), HealthHandler)
        self.health_server.daemon_threads = True
        threading.Thread(target=self.health_server.serve_forever, daemon=True).start()
        self.store = ConfigStore(Path(self.tmp.name) / "config.json")
        self.store.update(
            {"base_url": f"http://127.0.0.1:{self.health_server.server_port}"}
        )
        self.audio = FakeDaemonAudio()
        self.bridge = FakeBridge()
        self.server = daemon_module.create_server(
            "127.0.0.1",
            0,
            store=self.store,
            audio=self.audio,
            bridge=self.bridge,
        )
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.health_server.shutdown()
        self.health_server.server_close()
        self.tmp.cleanup()

    def test_state_and_config_endpoints(self):
        status, body = http_json(f"{self.base}/api/state")
        self.assertEqual(status, 200)
        self.assertIn("daemon", body)
        self.assertIn("config", body)
        self.assertIn("bridge", body)
        self.assertEqual(body["devices"]["microphones"][0]["name"], "mic0")
        self.assertTrue(body["virtual"]["ready"])
        self.assertEqual(body["daemon"]["version"], daemon_module.VERSION)

        status, body = http_json(
            f"{self.base}/api/config",
            method="PUT",
            payload={"language_a": "eng", "vad_threshold": 0.03, "subtitles": False},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["config"]["language_a"], "eng")
        self.assertEqual(body["config"]["vad_threshold"], 0.03)
        self.assertFalse(body["config"]["subtitles"])
        self.assertEqual(self.store.get()["language_a"], "eng")

        status, body = http_json(
            f"{self.base}/api/config", method="PUT", payload={"no_existe": 1}
        )
        self.assertEqual(status, 400)
        self.assertIn("no_existe", body["error"])

    def test_bridge_and_devices_endpoints(self):
        status, body = http_json(f"{self.base}/api/bridge/start", method="POST")
        self.assertEqual(status, 200)
        self.assertTrue(body["bridge"]["running"])
        self.assertIn("start", self.bridge.actions)

        status, body = http_json(f"{self.base}/api/bridge/stop", method="POST")
        self.assertEqual(status, 200)
        self.assertFalse(body["bridge"]["running"])
        self.assertIn("stop", self.bridge.actions)

        status, body = http_json(f"{self.base}/api/devices", method="GET")
        self.assertEqual(status, 200)
        self.assertEqual(body["devices"]["outputs"][0]["name"], "sink0")
        status, body = http_json(f"{self.base}/api/devices/refresh", method="POST")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(self.audio.ensured, 1)

        self.bridge.fail_start = "no se encontró parec"
        status, body = http_json(f"{self.base}/api/bridge/start", method="POST")
        self.assertEqual(status, 502)
        self.assertIn("parec", body["error"])
        self.assertIn("state", body)
        self.bridge.fail_start = ""

        self.bridge.turns = [{"id": 1}]
        status, body = http_json(f"{self.base}/api/turns/clear", method="POST")
        self.assertEqual(status, 200)
        self.assertEqual(body["bridge"]["turns"], [])
        self.assertIn("clear", self.bridge.actions)

    def test_health_endpoint(self):
        status, body = http_json(f"{self.base}/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["health"]["model_name"], "seamless-m4t-v2-large")
        self.assertEqual(body["health"]["version"], "2.2.0")

        status, body = http_json(
            f"{self.base}/api/health",
            method="POST",
            payload={"base_url": "no-es-url"},
        )
        self.assertEqual(status, 400)
        self.assertIn("base_url", body["error"])


if __name__ == "__main__":
    unittest.main()
