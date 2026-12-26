"""Streaming por fragmentos: continuidad y entrega progresiva."""
import io
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from seamless_driver.audio.bridge import VadSegmenter, StreamingPlaybackWorker, pcm16_to_wav, AudioBridge
from seamless_driver.core.config import ConfigStore, validate_config
from seamless_driver.engines import local
from seamless_driver.engines.local import LocalPipeline, LocalPipelineError, LocalTurn, NothingHeard
from seamless_driver.engines.local_worker import LocalWorker, join_fragments, split_ready


class StreamingTests(unittest.TestCase):
    def test_continuous_voice_chunks_have_no_loss_or_duplicate_preroll(self):
        vad = VadSegmenter(threshold=.01, silence_ms=400, min_utterance_ms=100,
                           max_utterance_ms=1000, streaming=True)
        frames = [bytes([i % 255, 0]) * 320 for i in range(120)]
        result = []
        for frame in frames:
            part = vad.feed(frame, .1)
            if part:
                result.append(part)
        for _ in range(20):
            part = vad.feed(b"\0\0" * 320, 0)
            if part:
                result.append(part)
        self.assertEqual(len(result), 2)  # sin pausas se corta a 1,5 veces el máximo
        joined, voice = b"".join(result), b"".join(frames)
        self.assertEqual(joined[:len(voice)], voice)
        self.assertEqual(joined[len(voice):].strip(b"\0"), b"")  # solo silencio

    def test_long_sentence_is_cut_at_a_pause_and_marked_partial(self):
        vad = VadSegmenter(threshold=.01, silence_ms=400, min_utterance_ms=100,
                           max_utterance_ms=1000, streaming=True)
        loud, quiet = b"\0\x10" * 320, b"\0\0" * 320
        signal = [loud] * 55 + [quiet] * 7 + [loud] * 20 + [quiet] * 25
        parts = []
        for frame in signal:
            part = vad.feed(frame, .1 if frame is loud else 0)
            if part is not None:
                parts.append((part, vad.partial))
        self.assertEqual(parts, [(loud * 55 + quiet * 6, True), (quiet + loud * 20, False)])

    def test_sentence_that_ends_in_the_cut_is_still_closed(self):
        vad = VadSegmenter(threshold=.01, silence_ms=400, min_utterance_ms=100,
                           max_utterance_ms=1000, streaming=True)
        parts = [vad.feed(b"\0\0" * 320, .1 if i < 50 else 0) for i in range(90)]
        self.assertEqual([len(p) for p in parts if p is not None], [56 * 640, 0])

    def test_fragments_are_joined_and_only_complete_text_is_translated(self):
        self.assertEqual(join_fragments("Quiero que vengas.", "Mañana a la reunión.", "es"),
                         "Quiero que vengas mañana a la reunión.")
        self.assertEqual(join_fragments("", "Hola.", "es"), "Hola.")
        self.assertEqual(split_ready("Hola a todos. Hoy vamos a", False), ("Hola a todos.", "Hoy vamos a"))
        self.assertEqual(split_ready("Hoy vamos a", False), ("", "Hoy vamos a"))
        self.assertEqual(split_ready("Gracias por venir hoy porque quiero", False, "es"),
                         ("Gracias por venir hoy", "porque quiero"))
        self.assertEqual(split_ready("Hoy vamos a", True), ("Hoy vamos a", ""))

    def test_text_left_over_goes_into_the_next_fragment(self):
        cfg = validate_config({})
        engine = mock.Mock()
        engine.converse.side_effect = [LocalTurn(b"", carry="Hoy vamos a"),
                                       LocalTurn(pcm16_to_wav(b"\0\0" * 160), translated_text="Today")]
        bridge = AudioBridge(mock.Mock(), pipeline=lambda: engine)
        bridge._playbacks = {"a": mock.Mock()}
        for wav, partial in ((b"wav", True), (b"", False), (b"", False)):
            job = {**cfg, "_partial": partial}
            bridge._job_queue.put(("a", wav, bridge._create_event("a", job), job))
        bridge._job_queue.put(None)
        bridge._worker_loop(threading.Event())
        self.assertEqual([c.kwargs["prefix"] for c in engine.converse.call_args_list], ["", "Hoy vamos a"])
        self.assertEqual([t["translated_text"] for t in bridge.snapshot()["turns"]], ["Today"])

    def test_a_noise_is_not_an_error_but_a_failure_is_until_it_recovers(self):
        cfg = validate_config({})
        engine = mock.Mock()
        bridge = AudioBridge(mock.Mock(), pipeline=lambda: engine)
        bridge._playbacks = {"a": mock.Mock(), "b": mock.Mock()}

        def turn(side, result):
            engine.converse.side_effect = [result]
            bridge._job_queue.put((side, b"wav", bridge._create_event(side, cfg), cfg))
            bridge._job_queue.put(None)
            bridge._worker_loop(threading.Event())
            state = bridge.snapshot()
            return state["error"], len(state["turns"])

        said = LocalTurn(pcm16_to_wav(b"\0\0" * 160), source_text="Hola", translated_text="Hi")
        self.assertEqual(turn("a", NothingHeard()), ("", 0))
        self.assertEqual(turn("a", LocalPipelineError("sin modelo")), ("sin modelo", 1))
        self.assertEqual(turn("a", NothingHeard()), ("sin modelo", 1))
        self.assertEqual(turn("b", said), ("sin modelo", 2))
        self.assertEqual(turn("a", said), ("", 3))

    def test_audio_without_words_has_its_own_error(self):
        worker = LocalWorker(Path("sin-modelos"))
        worker.models = mock.Mock()
        worker.models.transcribe.return_value = ""
        pipeline = LocalPipeline()
        with mock.patch.object(pipeline, "_request", side_effect=lambda request, **_: worker.handle(request)) as request, \
                mock.patch.object(local, "plan", return_value={"asr": "parakeet", "mt": "opus", "tts": "piper"}):
            with self.assertRaises(NothingHeard):
                pipeline.converse(b"wav", source_lang="spa", target_lang="eng", cfg=validate_config({}))
        request.assert_called_once()

    def test_microphone_off_stops_capture_and_translates_what_was_said(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = AudioBridge(ConfigStore(Path(tmp) / "config.json"), pipeline=mock.Mock())
            voice = [sys.executable, "-c",
                     "import sys,time\nwhile 1: sys.stdout.buffer.write(b'\\0\\x20'*320); sys.stdout.flush(); time.sleep(.005)"]
            stopped = threading.Event()
            with mock.patch("seamless_driver.audio.capture.capture_command", return_value=voice) as command:
                thread = threading.Thread(target=bridge._capture_loop,
                                          args=("a", "mic", validate_config({"min_utterance_ms": 100}), .01, stopped))
                self.addCleanup(stopped.set)
                thread.start()
                self.assertTrue(self.wait(lambda: bridge._talking))
                bridge.set_muted(True)
                self.assertTrue(self.wait(lambda: bridge._capture_procs["a"] is None))
                snapshot = bridge.snapshot()
                self.assertTrue(snapshot["muted"])
                self.assertEqual(snapshot["levels"]["a"], 0)
                self.assertFalse(bridge._hold_remote())
                self.assertEqual(snapshot["sides"]["a"]["error"], "")
                self.assertEqual(bridge._job_queue.qsize(), 1)
                bridge.set_muted(False)
                self.assertTrue(self.wait(lambda: bridge._talking))
                stopped.set()
                thread.join(3)
            command.assert_called_once()

    @staticmethod
    def wait(condition, seconds=5):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            time.sleep(.01)
        return condition()

    def test_stream_protocol_delivers_before_completion_and_reuses_worker(self):
        script = """
import sys,json,time
for line in sys.stdin.buffer:
 d=json.loads(line)
 if d['cmd']=='quit': break
 print(json.dumps({'ok':True,'event':'audio','audio_base64':d['audio_base64']}),flush=True)
 print(json.dumps({'ok':True,'audio_base64':'','source_text':'Hi','translated_text':'Hola'}),flush=True)
"""
        pipeline = LocalPipeline()
        proc = subprocess.Popen([sys.executable, "-c", script],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        pipeline._proc = proc
        models = {"parakeet", "opus/en-es", "piper/es_ES-sharvard-medium"}
        patch = mock.patch.object(local, "present", return_value=models)
        patch.start()
        self.addCleanup(patch.stop)
        try:
            for _ in range(2):
                chunks = []
                result = pipeline.converse(b"wav", source_lang="eng", target_lang="spa", cfg=validate_config({}),
                                               on_audio=chunks.append)
                self.assertEqual(chunks, [b"wav"])
                self.assertEqual(result.audio, b"")
                self.assertEqual(result.translated_text, "Hola")
        finally:
            pipeline.close()

    def test_pcm_playback_reuses_process_and_never_writes_wav_file(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.stdin = io.BytesIO()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("seamless_driver.audio.bridge.subprocess.Popen", return_value=proc) as popen:
            worker = StreamingPlaybackWorker(
                "a", device_provider=lambda: "test_sink",
                on_playing=lambda *args: None,
                on_error=lambda *args: self.fail(str(args)), work_dir=Path(tmp),
            )
            pcm = b"\1\0" * 160
            wav = pcm16_to_wav(pcm)
            worker._play(wav, 0)
            worker._play(wav, 0)
            self.assertEqual(proc.stdin.getvalue(), pcm * 2)
            popen.assert_called_once()
            self.assertEqual(list(Path(tmp).iterdir()), [])
            worker.interrupt()
            proc.terminate.assert_called_once()

    def test_each_turn_is_played_once_and_only_your_side_uses_your_voice(self):
        for side in ("a", "b"):
            for streaming in (True, False):
                cfg = validate_config({"streaming": streaming})
                stopped = threading.Event()
                engine = mock.Mock()
                engine.converse.return_value = LocalTurn(pcm16_to_wav(b"\0\0" * 160))
                bridge = AudioBridge(mock.Mock(), pipeline=lambda: engine)
                bridge._stop_event = stopped
                output = mock.Mock()
                bridge._playbacks = {side: output}
                event = bridge._create_event(side, cfg)
                bridge._job_queue.put((side, b"wav", event, cfg))
                bridge._job_queue.put(None)
                bridge._worker_loop(stopped)
                output.enqueue.assert_called_once()
                call = engine.converse.call_args.kwargs
                self.assertEqual(call["clone"], side == "a")
                self.assertEqual(call["source_lang"], "spa" if side == "a" else "eng")
                self.assertEqual(call["on_audio"] is not None, streaming)
                self.assertIn("first_audio_queued_ms", bridge.snapshot()["turns"][0])


if __name__ == "__main__":
    unittest.main()
