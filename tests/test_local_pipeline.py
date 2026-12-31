"""Motores locales: elección, protocolo e instalación, sin modelos ni red."""
import hashlib
import io
import json
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import wave
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from seamless_driver.audio.bridge import AudioBridge  # noqa: E402
from seamless_driver.core.config import validate_config  # noqa: E402
from seamless_driver.engines import catalog, local, local_worker  # noqa: E402
from seamless_driver.installers import models as installer  # noqa: E402

SPANISH_ENGLISH = {"parakeet", "whisper-base", "opus/es-en", "opus/en-es", "argos/es_en", "argos/en_es",
                   "piper/es_ES-sharvard-medium", "piper/en_US-lessac-medium", "neutts"}


def present(*names):
    return mock.patch.object(local, "present", return_value=set(names))


def wav_file(path: Path, seconds: float) -> Path:
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(16000)
        writer.writeframes(b"\0\0" * int(16000 * seconds))
    return path


class CatalogTests(unittest.TestCase):
    def test_every_language_has_its_models_pinned(self):
        for code, info in catalog.LANGUAGE_INFO.items():
            engines = [engine for engine in catalog.ENGINES["tts"] if catalog.needed("tts", engine, "en", info.short)]
            self.assertTrue(engines, code)
            names = [name for engine in engines for name in catalog.needed("tts", engine, "en", info.short)]
            if info.short != "en":
                names += catalog.argos_route("en", info.short) + catalog.argos_route(info.short, "en")
            for name in names:
                self.assertIn(name, catalog.components())
        for name, component in catalog.components().items():
            for item in component.get("files", []):
                self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$", name)

    def test_chosen_engine_is_replaced_only_when_it_cannot_serve_the_pair(self):
        cfg = validate_config({})
        with present(*SPANISH_ENGLISH, "argos/fr_en", "argos/en_fr", "piper/fr_FR-siwis-medium"):
            self.assertEqual(local.plan(cfg, "spa", "eng"),
                             {"source": "es", "target": "en", "asr": "parakeet", "mt": "opus", "tts": "piper"})
            self.assertEqual(local.plan({**cfg, "mt_engine": "argos"}, "spa", "eng")["mt"], "argos")
            self.assertEqual(local.plan(cfg, "spa", "fra")["mt"], "argos")
            self.assertEqual(local.plan({**cfg, "asr_engine": "whisper-turbo"}, "spa", "eng")["asr"], "parakeet")
        with present(*SPANISH_ENGLISH):
            with self.assertRaisesRegex(local.LocalPipelineError, "--languages spa,fra"):
                local.plan(cfg, "spa", "fra")
            with self.assertRaisesRegex(local.LocalPipelineError, "admitidos"):
                local.plan(cfg, "spa", "xyz")

    def test_ready_languages(self):
        self.assertEqual(catalog.ready_languages(set()), [])
        self.assertEqual(set(catalog.ready_languages(SPANISH_ENGLISH)), {"spa", "eng"})

    def test_own_voice_needs_recording_text_and_neutts(self):
        cfg = validate_config({"voice_clone": True, "voice_reference": "/tmp/a.wav", "voice_transcript": "Hola"})
        self.assertEqual(local.clone_profile(cfg)["language"], "es")
        with present(*SPANISH_ENGLISH):
            self.assertIn("grabación", local.clone_problem({**cfg, "voice_reference": ""}, "eng"))
            self.assertIn("WAV", local.clone_problem({**cfg, "voice_reference": "/no/existe.wav"}, "eng"))
        with mock.patch.object(local, "validate_reference"):
            with present(*SPANISH_ENGLISH):
                self.assertEqual(local.clone_problem(cfg, "eng"), "")
                self.assertIn("texto", local.clone_problem({**cfg, "voice_transcript": ""}, "eng"))
            with present(*(SPANISH_ENGLISH - {"neutts"})):
                self.assertIn("no está instalado", local.clone_problem(cfg, "eng"))

    def test_reference_length(self):
        with tempfile.TemporaryDirectory() as tmp:
            local.validate_reference(str(wav_file(Path(tmp) / "ok.wav", 6)))
            for seconds in (1, 25):
                with self.assertRaisesRegex(ValueError, "entre 3 y 20"):
                    local.validate_reference(str(wav_file(Path(tmp) / "no.wav", seconds)))
        with self.assertRaises(ValueError):
            local.validate_reference("")


class WorkerTests(unittest.TestCase):
    def test_sentences(self):
        self.assertEqual(local_worker.split_sentences("Hola. ¿Qué tal?\nBien"), ["Hola.", "¿Qué tal?", "Bien"])
        self.assertEqual(local_worker.split_sentences("你好。再见！"), ["你好。", "再见！"])
        pieces = local_worker.split_sentences("palabra " * 100, 50)
        self.assertTrue(all(len(piece) <= 50 for piece in pieces))
        self.assertEqual(" ".join(pieces).split(), ["palabra"] * 100)

    def test_worker_recovers_after_invalid_json(self):
        result = subprocess.run(
            [sys.executable, str(local.worker_script()), "--models", "/no/existe"],
            input=b'not-json\n{"cmd":"ping"}\n{"cmd":"translate","text":"Hola","source":"es","target":"en","mt":"opus"}\n'
                  b'{"cmd":"quit"}\n',
            capture_output=True, timeout=10, check=True)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([reply["ok"] for reply in replies], [False, True, False, True])
        self.assertIn("Falta el modelo opus/es-en", replies[2]["error"])


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        patch = present(*SPANISH_ENGLISH)
        patch.start()
        self.addCleanup(patch.stop)
        self.pipeline = local.LocalPipeline()
        self.addCleanup(self.pipeline.close)
        self.cfg = validate_config({})

    def worker(self, script: str) -> subprocess.Popen:
        self.pipeline._proc = subprocess.Popen(
            [sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        return self.pipeline._proc

    def test_large_audio_and_persistent_worker(self):
        # La petición supera el tamaño de una tubería; comprueba escritura completa.
        proc = self.worker("""
import sys, json
for line in sys.stdin.buffer:
    data=json.loads(line)
    if data["cmd"]=="quit": break
    print(json.dumps({"ok":True,"audio_base64":data["audio_base64"],
        "source_text":"Hola","translated_text":data["mt"]}),flush=True)
""")
        audio = b"\x01\x00" * 200000
        for _ in range(2):
            turn = self.pipeline.converse(audio, source_lang="spa", target_lang="eng", cfg=self.cfg, timeout=5)
            self.assertEqual(turn.audio, audio)
            self.assertEqual(turn.translated_text, "opus")
            self.assertEqual(turn.engines, "Parakeet v3 · Opus-MT · Piper")
            self.assertIs(self.pipeline._proc, proc)
        self.pipeline.close()
        self.assertIsNotNone(proc.poll())

    def test_timeout_terminates_worker(self):
        proc = self.worker("import sys,time; sys.stdin.buffer.readline(); time.sleep(60)")
        with self.assertRaisesRegex(local.LocalPipelineError, "demasiado"):
            self.pipeline.ping(timeout=0.1)
        self.assertIsNone(self.pipeline._proc)
        self.assertIsNotNone(proc.poll())

    def test_unsupported_language_never_starts_the_worker(self):
        with mock.patch.object(self.pipeline, "_request") as request:
            with self.assertRaises(local.LocalPipelineError):
                self.pipeline.converse(b"wav", source_lang="fra", target_lang="eng", cfg=self.cfg)
            request.assert_not_called()

    @mock.patch.object(local, "validate_reference", new=mock.Mock())
    def test_failed_voice_imitation_uses_the_normal_voice(self):
        cfg = {**self.cfg, "voice_clone": True, "voice_reference": "/tmp/a.wav", "voice_transcript": "Hola"}
        good = {"audio_base64": "UklGRg==", "translated_text": "Hello"}
        with mock.patch.object(self.pipeline, "_request",
                               side_effect=[local.LocalPipelineError("grabación ilegible"), good]) as request:
            turn = self.pipeline.converse(b"wav", source_lang="spa", target_lang="eng", cfg=cfg, clone=True)
        first, second = (call.args[0] for call in request.call_args_list)
        self.assertEqual((first["tts"], first["clone"]["path"]), ("neutts", "/tmp/a.wav"))
        self.assertEqual(second["tts"], "piper")
        self.assertNotIn("clone", second)
        self.assertIn("grabación ilegible", turn.warnings[0])
        # Lo que se oye del interlocutor nunca imita la voz del usuario.
        with mock.patch.object(self.pipeline, "_request", return_value=good) as request:
            self.pipeline.converse(b"wav", source_lang="eng", target_lang="spa", cfg=cfg)
        self.assertNotIn("clone", request.call_args.args[0])

    def test_unusable_voice_is_explained(self):
        cfg = {**self.cfg, "voice_clone": True}
        good = {"audio_base64": "UklGRg==", "translated_text": "Hello"}
        with mock.patch.object(self.pipeline, "_request", return_value=good) as request:
            turn = self.pipeline.converse(b"wav", source_lang="spa", target_lang="eng", cfg=cfg, clone=True)
        self.assertNotIn("clone", request.call_args.args[0])
        self.assertIn("falta la grabación", turn.warnings[0])
        with self.assertRaisesRegex(local.LocalPipelineError, "falta la grabación"):
            self.pipeline.voice_test(cfg)

    @mock.patch.object(local, "validate_reference", new=mock.Mock())
    def test_no_retry_after_partial_audio(self):
        cfg = {**self.cfg, "voice_clone": True, "voice_reference": "/tmp/a.wav", "voice_transcript": "Hola"}

        def partial(_payload, *, timeout, on_audio):
            on_audio(b"ya suena")
            raise local.LocalPipelineError("interrumpida")

        chunks = []
        with mock.patch.object(self.pipeline, "_request", side_effect=partial) as request:
            with self.assertRaises(local.LocalPipelineError):
                self.pipeline.converse(b"wav", source_lang="spa", target_lang="eng", cfg=cfg, clone=True,
                                       on_audio=chunks.append)
            request.assert_called_once()
        self.assertEqual(chunks, [b"ya suena"])


class TinyAsrTests(unittest.TestCase):
    def test_each_language_uses_its_pack(self):
        self.assertEqual(catalog.needed("asr", "tinyasr", "es", "en"), ["tinyasr/en-es-it-pt"])
        self.assertEqual(catalog.needed("asr", "tinyasr", "en", "es"), ["tinyasr/en-ru-uk"])
        self.assertEqual(catalog.needed("asr", "tinyasr", "de", "es"), ["tinyasr/fr-de"])
        self.assertIsNone(catalog.needed("asr", "tinyasr", "ja", "es"))
        self.assertEqual(set(installer.selection(["spa", "eng"], ["tinyasr"])),
                         {"tinyasr/en-es-it-pt", "tinyasr/en-ru-uk"})

    def test_plan_falls_back_and_simultaneous_uses_parakeet(self):
        cfg = validate_config({"asr_engine": "tinyasr"})
        present = SPANISH_ENGLISH | {"tinyasr/en-es-it-pt", "tinyasr/en-ru-uk", "piper/ja"}
        with mock.patch.object(local, "present", return_value=present):
            self.assertEqual(local.plan(cfg, "spa", "eng")["asr"], "tinyasr")
            self.assertEqual(local.plan(cfg, "fra", "eng", ("asr",))["asr"], "parakeet")  # falta su paquete
            self.assertTrue(local.simultaneous_ready(cfg, "spa", "eng"))
            self.assertEqual(local._live_config(cfg)["asr_engine"], "parakeet")

    def test_both_packs_stay_loaded_until_the_engine_changes(self):
        import numpy as np

        models = local_worker.LocalModels(Path("/nada"))
        model = mock.Mock(recognize=mock.Mock(return_value=" hola "))
        with mock.patch.object(models, "_load", return_value=model) as load, \
                mock.patch.object(local_worker, "wav_to_float32", return_value=np.zeros(16000, np.float32)):
            for language in ("es", "en", "es"):
                self.assertEqual(models.transcribe(b"wav", language, "tinyasr"), "hola")
                self.assertEqual(model.recognize.call_args.kwargs["language"], language)
            self.assertEqual(load.call_count, 2)
            self.assertEqual(models.loaded, ["tinyasr/en-es-it-pt", "tinyasr/en-ru-uk"])
            models._recognizer("parakeet")
            self.assertEqual(models.loaded, ["parakeet"])


class ModelInstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dest = self.root / "models"
        patch = mock.patch("sys.stdout", new_callable=io.StringIO)
        patch.start()
        self.addCleanup(patch.stop)

    def install(self, name, component, **options):
        with mock.patch.object(catalog, "components", return_value={name: component}):
            return installer.install([name], self.dest, cache=self.root / "cache", **options)

    def test_files_are_copied_verified_and_repaired(self):
        source = self.root / "source"
        source.mkdir()
        (source / "a.bin").write_bytes(b"modelo")
        digest = hashlib.sha256(b"modelo").hexdigest()
        component = {"files": [{"path": "a.bin", "url": "https://ejemplo.invalid/a", "sha256": digest}]}
        with mock.patch.object(installer, "download") as download:
            self.install("piper/x", component, source=source)
            (self.dest / "a.bin").write_bytes(b"roto")
            self.install("piper/x", component, source=source)
            download.assert_not_called()
        self.assertEqual((self.dest / "a.bin").read_bytes(), b"modelo")

    def test_argos_package_is_extracted_without_escaping(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as bundle:
            bundle.writestr("es_en/metadata.json", "{}")
            bundle.writestr("es_en/model/model.bin", "pesos")
            bundle.writestr("es_en/stanza/otro.pt", "sobra")
            bundle.writestr("es_en/../../fuera.txt", "malo")
        digest = hashlib.sha256(data.getvalue()).hexdigest()
        component = {"archive": {"urls": ["https://ejemplo.invalid/a"], "sha256": digest}}

        def download(_urls, _digest, cache, _label):
            cache.mkdir(parents=True, exist_ok=True)
            (cache / "p").write_bytes(data.getvalue())
            return cache / "p"

        with mock.patch.object(installer, "download", side_effect=download) as fetch:
            self.install("argos/es_en", component)
            self.install("argos/es_en", component)
            fetch.assert_called_once()
        files = sorted(path.relative_to(self.dest).as_posix() for path in self.dest.rglob("*") if path.is_file())
        self.assertEqual(files, [f"argos/es_en/{name}" for name in ("installed.json", "metadata.json", "model/model.bin")])
        self.assertFalse(list(self.root.rglob("fuera.txt")))

    def test_download_tries_the_next_source_and_checks_the_hash(self):
        def reply(body):
            response = mock.MagicMock(status=200)
            response.__enter__.return_value = response
            response.read.side_effect = [body, b""]
            return response

        digest = hashlib.sha256(b"bueno").hexdigest()
        with mock.patch.object(installer.urllib.request, "urlopen", side_effect=[reply(b"otro"), reply(b"bueno")]):
            path = installer.download(["https://a.invalid", "https://b.invalid"], digest, self.root / "cache", "x")
        self.assertEqual(path.read_bytes(), b"bueno")
        with mock.patch.object(installer.urllib.request, "urlopen", side_effect=[reply(b"otro")]):
            path.unlink()
            with self.assertRaisesRegex(installer.InstallError, "SHA-256"):
                installer.download(["https://a.invalid"], digest, self.root / "cache", "x")

    def test_model_with_terms_does_not_stop_the_rest(self):
        url = "https://huggingface.co/neuphonic/x"
        error = urllib.error.HTTPError(url, 401, "", {}, None)
        with mock.patch.object(installer.urllib.request, "urlopen", side_effect=error):
            denied = self.install("neutts", {"files": [{"path": "n", "url": url, "sha256": "0" * 64}]})
        self.assertEqual(denied, ["neutts"])

    def test_token_is_only_sent_to_hugging_face_and_not_redirected(self):
        with mock.patch.dict("os.environ", {"HF_TOKEN": "clave"}):
            request = installer._request("https://huggingface.co/x", 0)
            self.assertEqual(request.unredirected_hdrs["Authorization"], "Bearer clave")
            self.assertNotIn("Authorization", request.headers)
            self.assertFalse(installer._request("https://argos-net.com/x", 0).has_header("Authorization"))

    def test_selection_covers_what_the_languages_need(self):
        names = installer.selection(["spa", "eng", "fra"], installer.ENGINES)
        self.assertEqual(set(catalog.ready_languages(set(names))), {"spa", "eng", "fra"})
        self.assertEqual(set(installer.selection(["spa", "eng"], ["opus"])), {"opus/es-en", "opus/en-es"})


class BridgeCancellationTests(unittest.TestCase):
    def test_completed_turn_after_stop_is_not_played(self):
        entered, release, stop = threading.Event(), threading.Event(), threading.Event()
        cfg = validate_config({})
        engine = mock.Mock()

        def converse(*_args, **_kwargs):
            entered.set()
            release.wait(5)
            return local.LocalTurn(b"RIFF")

        engine.converse.side_effect = converse
        bridge = AudioBridge(mock.Mock(), pipeline=lambda: engine)
        bridge._stop_event = stop
        playback = mock.Mock()
        bridge._playbacks = {"a": playback}
        event_id = bridge._create_event("a", cfg)
        old_queue = bridge._job_queue
        old_queue.put(("a", b"wav", event_id, cfg))
        thread = threading.Thread(target=bridge._worker_loop, args=(stop,))
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            stop.set()
            # Simula una nueva generación del puente antes de acabar el turno.
            bridge._job_queue = queue.Queue()
            bridge._stop_event = threading.Event()
            bridge._processing["a"] = 2
            release.set()
            thread.join(3)
            self.assertFalse(thread.is_alive())
            playback.enqueue.assert_not_called()
            self.assertEqual(old_queue.unfinished_tasks, 0)
            self.assertEqual(bridge._processing["a"], 2)
            self.assertEqual(bridge.snapshot()["error"], "")
        finally:
            release.set()
            stop.set()
            thread.join(5)


if __name__ == "__main__":
    unittest.main()
