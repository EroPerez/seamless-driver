"""Streaming por fragmentos: continuidad, entrega progresiva y respaldo."""
import base64
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from seamless_driver.audio.bridge import VadSegmenter, StreamingPlaybackWorker, pcm16_to_wav, AudioBridge
from seamless_driver.core.client import SeamlessDriver, SeamlessError, TurnResult, validate_config
from seamless_driver.engines.local import LocalPipeline, LocalPipelineError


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
        self.assertEqual(len(result), 3)
        self.assertEqual(b"".join(result), b"".join(frames))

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
        try:
            for _ in range(2):
                chunks = []
                result = pipeline.converse(b"wav", source_lang="eng", target_lang="spa", on_audio=chunks.append)
                self.assertEqual(chunks, [b"wav"])
                self.assertEqual(result.audio, b"")
                self.assertEqual(result.translated_text, "Hola")
        finally:
            pipeline.close()

    def test_no_remote_retry_after_partial_audio(self):
        driver = SeamlessDriver("http://127.0.0.1:1")
        def partial(*args, **kwargs):
            kwargs["on_audio"](b"already played")
            raise LocalPipelineError("síntesis interrumpida")
        with mock.patch("seamless_driver.engines.local.get_default_pipeline") as local, \
                mock.patch.object(driver, "_s2st") as remote:
            local.return_value.converse.side_effect = partial
            chunks = []
            with self.assertRaises(SeamlessError):
                driver.converse(b"wav", source_lang="eng", target_lang="spa", on_audio=chunks.append)
            remote.assert_not_called()
            self.assertEqual(chunks, [b"already played"])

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

    def test_remote_and_cascade_fragment_results_are_played_once(self):
        for mode in ("s2st", "cascade"):
            cfg = validate_config({"pipeline": mode, "subtitles": False})
            stopped = threading.Event()
            driver = mock.Mock()
            driver.converse.return_value = TurnResult(pcm16_to_wav(b"\0\0"*160), pipeline=mode)
            bridge = AudioBridge(mock.Mock(), driver_factory=lambda _: driver)
            bridge._stop_event = stopped
            output = mock.Mock()
            bridge._playbacks = {"a": output}
            event = bridge._create_event("a", cfg)
            bridge._job_queue.put(("a", b"wav", event, cfg))
            bridge._job_queue.put(None)
            bridge._worker_loop(stopped)
            output.enqueue.assert_called_once()
            self.assertEqual(driver.converse.call_args.kwargs["pipeline"], mode)
            self.assertIn("first_audio_queued_ms", bridge.snapshot()["turns"][0])


if __name__ == "__main__":
    unittest.main()
