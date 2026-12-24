"""Ruta local, respaldo y protocolo persistente, sin modelos ni red externa."""
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from seamless_driver.engines import local as local_pipeline
from seamless_driver.installers import local_models as installer
from seamless_driver.core.client import SeamlessDriver, SeamlessError, TurnResult, validate_config
from seamless_driver.audio.bridge import AudioBridge


class RoutingTests(unittest.TestCase):
    def test_local_default_returns_text_without_remote_requests(self):
        driver = SeamlessDriver("http://127.0.0.1:1")
        turn = local_pipeline.LocalTurn(b"RIFF", source_text="Hola", translated_text="Hello")
        with mock.patch.object(local_pipeline, "get_default_pipeline") as get, \
                mock.patch.object(driver, "_request") as remote:
            get.return_value.converse.return_value = turn
            result = driver.converse(b"wav", source_lang="spa", target_lang="eng", subtitles=False)
        self.assertEqual(validate_config({})["pipeline"], "local")
        self.assertEqual(result.pipeline, "local")
        self.assertEqual(result.translated_text, "Hello")
        remote.assert_not_called()

    def test_fallback_chain_and_disabled_fallback(self):
        driver = SeamlessDriver("http://127.0.0.1:1")
        with mock.patch.object(local_pipeline, "get_default_pipeline") as get, \
                mock.patch.object(driver, "speech_translate", side_effect=SeamlessError("caído")) as speech, \
                mock.patch.object(driver, "_cascade", return_value=TurnResult(b"RIFF", pipeline="cascade")) as cascade:
            get.return_value.converse.side_effect = local_pipeline.LocalPipelineError("sin modelos")
            result = driver.converse(b"wav", source_lang="spa", target_lang="eng", subtitles=False)
            self.assertEqual(result.pipeline, "cascade")
            notes = cascade.call_args.kwargs["warnings"]
            self.assertEqual(len(notes), 2)
            speech.reset_mock()
            cascade.reset_mock()
            with self.assertRaisesRegex(SeamlessError, "sin modelos"):
                driver.converse(b"wav", source_lang="spa", target_lang="eng", fallback=False)
            speech.assert_not_called()
            cascade.assert_not_called()

    def test_unsupported_pair_never_starts_local_worker(self):
        pipeline = local_pipeline.LocalPipeline()
        with mock.patch.object(pipeline, "_request") as request:
            with self.assertRaises(local_pipeline.LocalPipelineError):
                pipeline.converse(b"wav", source_lang="fra", target_lang="eng")
            request.assert_not_called()


class ProtocolTests(unittest.TestCase):
    def test_large_audio_and_persistent_worker(self):
        # La petición supera el tamaño de una tubería; comprueba escritura completa.
        script = """
import sys, json, base64
for line in sys.stdin.buffer:
    data=json.loads(line)
    if data["cmd"]=="quit": break
    print(json.dumps({"ok":True,"audio_base64":data["audio_base64"],
        "source_text":"Hola","translated_text":"Hello"}),flush=True)
"""
        pipeline = local_pipeline.LocalPipeline()
        proc = subprocess.Popen([sys.executable, "-c", script],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        pipeline._proc = proc
        try:
            for _ in range(2):
                audio = b"\x01\x00" * 200000
                turn = pipeline.converse(audio, source_lang="spa", target_lang="eng", timeout=5)
                self.assertEqual(turn.audio, audio)
                self.assertIs(pipeline._proc, proc)
        finally:
            pipeline.close()
        self.assertIsNotNone(proc.poll())

    def test_timeout_terminates_worker(self):
        pipeline = local_pipeline.LocalPipeline()
        proc = subprocess.Popen(
            [sys.executable, "-c", "import sys,time; sys.stdin.buffer.readline(); time.sleep(60)"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        )
        pipeline._proc = proc
        try:
            with self.assertRaisesRegex(local_pipeline.LocalPipelineError, "demasiado"):
                pipeline.status(timeout=0.1)
            self.assertIsNone(pipeline._proc)
            self.assertIsNotNone(proc.poll())
        finally:
            pipeline.close()

    def test_worker_recovers_after_invalid_json(self):
        result = subprocess.run(
            [sys.executable, str(Path(local_pipeline.__file__).with_name("local_worker.py"))],
            input=b'not-json\n{"cmd":"ping"}\n{"cmd":"quit"}\n',
            capture_output=True, timeout=5, check=True,
        )
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertFalse(replies[0]["ok"])
        self.assertTrue(replies[1]["ok"])


class ModelInstallTests(unittest.TestCase):
    def test_copy_publish_verify_and_corruption(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            source.mkdir()
            (source / "test.bin").write_bytes(b"modelo")
            digest = hashlib.sha256(b"modelo").hexdigest()
            dest = Path(tmp) / "models"
            with mock.patch.object(installer, "REQUIRED_FILES", ("test.bin",)), \
                    mock.patch.object(installer, "EXPECTED_HASHES", {"test.bin": digest}), \
                    mock.patch.object(installer, "_install_whisper") as download, \
                    mock.patch("sys.stdout", new_callable=io.StringIO):
                installer.install(dest, source=source, cache=Path(tmp) / "cache")
                download.assert_not_called()
                self.assertTrue(installer.verify_installed(dest)[0])
                (dest / "test.bin").write_bytes(b"roto")
                self.assertFalse(installer.verify_installed(dest)[0])
                installer.install(dest, source=source, cache=Path(tmp) / "cache")
                self.assertEqual((dest / "test.bin").read_bytes(), b"modelo")


class VoiceCloneTests(unittest.TestCase):
    def test_config_and_reference_validation(self):
        cfg = validate_config({"voice_clone": "true", "voice_reference": " /tmp/ref.wav "})
        self.assertTrue(cfg["voice_clone"])
        self.assertEqual(cfg["voice_reference"], "/tmp/ref.wav")
        self.assertFalse(validate_config({})["voice_clone"])
        from seamless_driver.engines import xtts as xtts_pipeline
        self.assertIn("available", xtts_pipeline.status(""))
        with self.assertRaises(ValueError):
            xtts_pipeline.validate_reference("")

    def test_xtts_failure_before_audio_falls_back_to_normal_voice(self):
        from seamless_driver.audio.bridge import AudioBridge
        cfg = validate_config(
            {"pipeline": "s2st", "voice_clone": True, "voice_reference": "/tmp/ref.wav"}
        )
        driver = mock.Mock()
        driver.converse.side_effect = [
            TurnResult(b"", source_text="Hello", translated_text="Hola", pipeline="text"),
            TurnResult(b"RIFF", pipeline="local"),
        ]
        bridge = AudioBridge(mock.Mock(), driver_factory=lambda _: driver)
        with mock.patch("seamless_driver.engines.xtts.get_pipeline") as xtts:
            xtts.return_value.synthesize_voice.side_effect = RuntimeError("sin modelo")
            result = bridge._voice_turn(driver, b"wav", cfg, "eng", "spa", None)
        self.assertEqual(result.pipeline, "local")
        self.assertEqual(driver.converse.call_count, 2)


class BridgeCancellationTests(unittest.TestCase):
    def test_completed_turn_after_stop_is_not_played_or_submitted(self):
        entered = threading.Event()
        release = threading.Event()
        stop = threading.Event()
        cfg = validate_config({})
        driver = mock.Mock()
        def converse(*args, **kwargs):
            entered.set()
            release.wait(5)
            return TurnResult(b"RIFF", pipeline="s2st")
        driver.converse.side_effect = converse
        bridge = AudioBridge(mock.Mock(), driver_factory=lambda _: driver)
        bridge._stop_event = stop
        playback = mock.Mock()
        bridge._playbacks = {"a": playback}
        executor = ThreadPoolExecutor(max_workers=1)
        bridge._subtitle_executor = executor
        event_id = bridge._create_event("a", cfg)
        old_queue = bridge._job_queue
        old_queue.put(("a", b"wav", event_id, cfg))
        thread = threading.Thread(target=bridge._worker_loop, args=(stop,))
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            stop.set()
            executor.shutdown(wait=False)
            # Simula una nueva generación del puente antes de acabar el turno.
            import queue
            bridge._job_queue = queue.Queue()
            bridge._stop_event = threading.Event()
            bridge._processing["a"] = 2
            release.set()
            thread.join(3)
            self.assertFalse(thread.is_alive())
            playback.enqueue.assert_not_called()
            self.assertEqual(old_queue.unfinished_tasks, 0)
            self.assertEqual(bridge._processing["a"], 2)
            self.assertEqual(bridge._last_error, "")
        finally:
            release.set()
            stop.set()
            thread.join(5)
            executor.shutdown()


if __name__ == "__main__":
    unittest.main()
