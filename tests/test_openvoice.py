"""Clonación con OpenVoice: servicio, rutas, API y línea de comandos, sin modelos ni PyTorch."""

from __future__ import annotations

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
from seamless_driver.core.config import ConfigStore, validate_config  # noqa: E402
from seamless_driver.engines import catalog, local, openvoice  # noqa: E402
from seamless_driver.engines.local_worker import WorkerError  # noqa: E402
from seamless_driver.engines.voice_cloner import VoiceClonerService  # noqa: E402
from seamless_driver.installers import models as installer, openvoice as install_openvoice  # noqa: E402
from seamless_driver.web import daemon  # noqa: E402


class TemporaryFolder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.reference = self.root / "voz.wav"
        self.reference.write_bytes(b"mi voz")


class ReadyTests(TemporaryFolder):
    def test_only_complete_languages_are_offered(self):
        cfg = validate_config({})
        with mock.patch.object(openvoice, "openvoice_python", return_value=self.root / "python"):
            self.assertEqual(openvoice.ready_languages(cfg), [])
            (self.root / "python").touch()
            with mock.patch.object(openvoice.OpenVoicePaths, "missing",
                                   lambda _paths, code: None if code in ("es", "ja") else Path("falta")):
                self.assertEqual(openvoice.ready_languages(cfg), ["spa", "jpn"])


class FakeService(VoiceClonerService):
    """El servicio real con modelos simulados."""

    def __init__(self, root: Path) -> None:
        paths = openvoice.OpenVoicePaths(root / "models", root / "checkpoints_v2")
        output = root / "salida"
        output.mkdir(exist_ok=True)
        super().__init__(paths, root / "voices", output)
        self.extracted: list[Path] = []
        self.converter = mock.Mock()
        self.converter.convert.side_effect = lambda base, source, target, final: Path(final).write_bytes(
            Path(base).read_bytes() + f"|{source}>{target}".encode())
        self.melo = mock.Mock()
        self.melo.tts_to_file.side_effect = lambda text, speaker, path, **_options: Path(path).write_text(text)

    def _tone_converter(self):
        return self.converter

    def _speaker(self, code):
        return self.melo, 0, code

    def _extract(self, path, stored):
        self.extracted.append(path)
        stored.parent.mkdir(exist_ok=True)
        stored.write_bytes(b"timbre")
        return "timbre"


class ServiceTests(TemporaryFolder):
    def setUp(self):
        super().setUp()
        self.service = FakeService(self.root)

    def outputs(self):
        return list((self.root / "salida").iterdir())

    def test_synthesis_returns_the_converted_file_and_removes_the_base_one(self):
        voice = self.service.add_voice(self.reference)
        audio = Path(self.service.synthesize("Hola", voice, "ES", 1.2))
        self.assertEqual(audio.read_bytes(), b"Hola|es>timbre")
        self.assertEqual(self.outputs(), [audio])
        self.assertEqual(self.service.melo.tts_to_file.call_args.kwargs["speed"], 1.2)

    def test_the_same_recording_is_analysed_only_once(self):
        voice = self.service.add_voice(self.reference)
        copy = self.root / "copia.wav"
        copy.write_bytes(self.reference.read_bytes())
        self.assertEqual(self.service.add_voice(copy), voice)
        restarted = FakeService(self.root)
        self.assertEqual(restarted.add_voice(self.reference), voice)
        self.assertEqual((len(self.service.extracted), restarted.extracted), (1, []))
        self.reference.write_bytes(b"otra voz")
        self.assertNotEqual(self.service.add_voice(self.reference), voice)
        self.assertEqual(len(self.service.extracted), 2)

    def test_nothing_is_left_behind_when_a_model_fails(self):
        voice = self.service.add_voice(self.reference)
        for step in (self.service.melo.tts_to_file, self.service.converter.convert):
            before, step.side_effect = step.side_effect, RuntimeError("sin memoria")
            with self.assertRaisesRegex(WorkerError, "sin memoria"):
                self.service.synthesize("Hola", voice)
            step.side_effect = before
            self.assertEqual(self.outputs(), [])

    def test_wrong_requests_are_explained(self):
        voice = self.service.add_voice(self.reference)
        with self.assertRaisesRegex(WorkerError, "No existe la grabación"):
            self.service.add_voice(self.root / "nada.wav")
        for arguments, message in ((("Hola", voice, "DE"), "no admite"), (("Hola", "desconocida"), "No existe la voz"),
                                   (("Hola", "../voz"), "nombre de la voz"), ((" ", voice), "No hay texto"),
                                   (("Hola", voice, "ES", 9.0), "velocidad")):
            with self.assertRaisesRegex(WorkerError, message):
                self.service.synthesize(*arguments)
        self.assertEqual(self.outputs(), [])

    def test_a_request_returns_the_audio_and_deletes_the_file(self):
        reply = self.service.handle({"cmd": "clone", "text": "Hola", "reference": str(self.reference), "language": "es"})
        self.assertTrue(reply["ok"])
        self.assertTrue(reply["audio_base64"])
        self.assertEqual(self.outputs(), [])


class SetupTests(TemporaryFolder):
    def test_languages(self):
        self.assertEqual([openvoice.language(code) for code in ("ES", "spa", "en", "JP", "jpn")],
                         ["es", "es", "en", "ja", "ja"])
        for code in ("deu", "KR", "", None):
            with self.assertRaises(ValueError):
                openvoice.language(code)

    def test_paths_follow_the_setting_and_report_what_is_missing(self):
        with mock.patch.dict("os.environ", SEAMLESS_DRIVER_MODELS=str(self.root)):
            paths = openvoice.OpenVoicePaths.from_config(validate_config({}))
            for name in ("openvoice", "openvoice/es"):
                for file in catalog.component_files(name):
                    (self.root / file).parent.mkdir(parents=True, exist_ok=True)
                    (self.root / file).touch()
            self.assertIsNone(paths.missing("es"))
            self.assertEqual(paths.missing("en"), paths.base_embedding("en"))
            custom = openvoice.OpenVoicePaths.from_config(validate_config({"openvoice_checkpoints": "/otra"}))
            self.assertEqual(custom.converter_config, Path("/otra/converter/config.json"))
            self.assertEqual(custom.missing("es"), custom.converter_config)

    def test_it_is_optional_and_only_its_languages_are_installed(self):
        self.assertFalse([name for name in installer.selection(["spa", "eng"], installer.ENGINES)
                          if name.startswith("openvoice")])
        for code in openvoice.LANGUAGES:
            self.assertIn(f"openvoice/{code}", catalog.components())
        with mock.patch.object(install_openvoice, "environment") as environment, \
                mock.patch.object(installer, "install") as install, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(install_openvoice.main(["--languages", "spa,deu,eng"]), 0)
        self.assertEqual(environment.call_args.args[1], ["es", "en"])
        self.assertEqual(install.call_args.args[0], ["openvoice", "openvoice/es", "openvoice/en"])

    def test_the_process_speaks_the_worker_protocol(self):
        paths = openvoice.OpenVoicePaths(self.root, self.root)
        with mock.patch.dict("os.environ", SEAMLESS_DRIVER_OPENVOICE_PYTHON_BIN=sys.executable):
            cloner = openvoice.VoiceCloner(paths, self.root / "voices")
        self.addCleanup(cloner.close)
        for _ in range(2):
            with self.assertRaisesRegex(local.LocalPipelineError, "Comando desconocido: ping"):
                cloner.ping()


class EntryPointTests(TemporaryFolder):
    def setUp(self):
        super().setUp()
        self.store = ConfigStore(self.root / "config.json")
        self.store.update({"voice_reference": str(self.reference)})
        self.cloner = mock.Mock()
        self.cloner.clone.return_value = b"RIFF"
        for patch in (mock.patch.object(openvoice, "get_cloner", return_value=self.cloner),
                      mock.patch.object(openvoice, "problem", return_value="")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_api(self):
        server = daemon.create_server("127.0.0.1", 0, store=self.store, bridge=mock.Mock())
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def call(payload):
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_port}/api/voice-clone", data=json.dumps(payload).encode())
            try:
                with urllib.request.urlopen(request, timeout=5) as reply:
                    return reply.status, reply.read()
            except urllib.error.HTTPError as exc:
                with exc:
                    return exc.code, exc.read()

        self.assertEqual(call({"text": "Hola", "target_lang": "spa", "speed": 1.1}), (200, b"RIFF"))
        self.cloner.clone.assert_called_once_with("Hola", reference=str(self.reference), language="es", speed=1.1)
        for wrong in ({"text": ""}, {"text": "Hola", "target_lang": "deu"}, {"text": "Hola", "speed": "x"},
                      {"text": "Hola", "speed": 5}):
            self.assertEqual(call(wrong)[0], 400, wrong)
        with mock.patch.object(openvoice, "problem", return_value="OpenVoice no está instalado."):
            status, body = call({"text": "Hola"})
        self.assertEqual(status, 502)
        self.assertIn("no está instalado", json.loads(body)["error"])

    def test_command(self):
        result = self.root / "clon.wav"
        self.assertEqual(cli.main(["--config", str(self.store.path), "clone", "Hola", "--lang", "eng",
                                   "--reference", "otra.wav", "-o", str(result)]), 0)
        self.assertEqual(result.read_bytes(), b"RIFF")
        self.cloner.clone.assert_called_once_with("Hola", reference="otra.wav", language="en", speed=1.0)


if __name__ == "__main__":
    unittest.main()
