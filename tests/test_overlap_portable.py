"""Turnos sin pérdidas y soporte de Windows/macOS (sin audio real)."""
import io
import json
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from seamless_driver.audio import capture as audio_io  # noqa: E402
from seamless_driver import i18n
from seamless_driver.core import client as seamless_driver  # noqa: E402
from seamless_driver.installers import portable as install_portable  # noqa: E402
from seamless_driver.web import daemon  # noqa: E402
from seamless_driver.audio.bridge import StreamingPlaybackWorker, VadSegmenter, pcm16_to_wav  # noqa: E402
from seamless_driver.core.client import ConfigStore, validate_config  # noqa: E402
from seamless_driver.audio.devices import PortAudioDeviceManager  # noqa: E402


class OverlapTests(unittest.TestCase):
    def test_default_waits_and_invalid_value_is_rejected(self):
        self.assertEqual(validate_config({})["overlap"], "wait")
        with self.assertRaises(ValueError):
            validate_config({"overlap": "otro"})

    def test_held_audio_is_played_complete_afterwards(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.stdin = io.BytesIO()
        talking = threading.Event()
        talking.set()
        pcm = b"\1\0" * 4000  # 250 ms: tres trozos
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("seamless_driver.audio.bridge.subprocess.Popen", return_value=proc):
            worker = StreamingPlaybackWorker(
                "b", device_provider=lambda: "sink", on_playing=lambda *a: None,
                on_error=lambda *a: self.fail(str(a)), work_dir=Path(tmp),
                hold=talking.is_set,
            )
            thread = threading.Thread(target=worker._play, args=(pcm16_to_wav(pcm), 0))
            thread.start()
            thread.join(0.15)
            self.assertEqual(proc.stdin.getvalue(), b"")
            talking.clear()
            thread.join(2)
            self.assertEqual(proc.stdin.getvalue(), pcm)

    def test_short_tail_of_a_chunked_sentence_is_kept(self):
        vad = VadSegmenter(threshold=.01, silence_ms=100, min_utterance_ms=200,
                           max_utterance_ms=400, streaming=True, pre_roll_ms=20)
        loud, quiet = b"\0\x10" * 320, b"\0\0" * 320
        parts = [vad.feed(loud, .1) for _ in range(22)]
        parts += [vad.feed(quiet, 0) for _ in range(5)]
        self.assertEqual(b"".join(p for p in parts if p), loud * 22)


class PortableTests(unittest.TestCase):
    def test_non_linux_uses_helper_process(self):
        with mock.patch.object(audio_io, "LINUX", False):
            command = audio_io.playback_command("CABLE Input", 22050, 1)
            self.assertEqual(command[:3], [sys.executable, audio_io.__file__, "play"])
            self.assertEqual(audio_io.required_binaries(), ())

    def test_windows_cables_are_detected_and_not_listed_as_physical(self):
        names = {
            "output": ["CABLE-B Input (VB-Audio)", "CABLE Input (VB-Audio)", "Auriculares"],
            "input": ["CABLE Output (VB-Audio)", "CABLE-B Output (VB-Audio)", "Micrófono"],
        }
        with mock.patch.object(audio_io, "device_names", names.__getitem__):
            manager = PortAudioDeviceManager(platform="win32")
            self.assertTrue(manager.virtual_status()["ready"])
            self.assertEqual(manager.mic_playback_device(), "CABLE Input (VB-Audio)")
            self.assertEqual(manager.call_capture_source(), "CABLE-B Output (VB-Audio)")
            self.assertEqual(
                [d["name"] for d in manager.list_devices()["outputs"]], ["Auriculares"])

    def test_missing_cables_are_reported(self):
        with mock.patch.object(audio_io, "device_names", return_value=["Altavoces"]):
            status = PortAudioDeviceManager(platform="darwin").virtual_status()
            self.assertFalse(status["ready"])
            self.assertIn("blackhole", status["error"])

    def test_panel_served_and_foreign_origin_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = daemon.create_server(
                "127.0.0.1", 0, store=ConfigStore(Path(tmp) / "c.json"), bridge=mock.Mock())
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}"
            try:
                with urllib.request.urlopen(url + "/", timeout=5) as reply:
                    self.assertIn(b"Seamless Driver", reply.read())
                request = urllib.request.Request(
                    url + "/api/bridge/start", method="POST",
                    headers={"Origin": "http://ejemplo.invalid"})
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(request, timeout=5)
                self.assertEqual(caught.exception.code, 403)
                caught.exception.close()
                server.context.bridge.start.assert_not_called()
                # La web y sus herramientas salen del mismo servicio.
                with urllib.request.urlopen(url + "/api/languages", timeout=5) as reply:
                    self.assertEqual(json.load(reply)["names_es"]["spa"], "Español")
                # El icono es el de la app de escritorio.
                svg = Path(__file__).resolve().parents[1] / "assets" / "io.github.seamlessdriver.App.svg"
                with urllib.request.urlopen(url + "/icon.svg", timeout=5) as reply:
                    self.assertEqual(reply.read(), svg.read_bytes())
                with urllib.request.urlopen(url + "/favicon.ico", timeout=5) as reply:
                    self.assertEqual(reply.read(4), b"\x00\x00\x01\x00")
                # La grabación de referencia se sube; una no válida no se guarda.
                upload = urllib.request.Request(
                    url + "/api/voice-reference", data=b"no es un wav", method="POST")
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(upload, timeout=5)
                self.assertEqual(caught.exception.code, 400)
                caught.exception.close()
                self.assertEqual(list(Path(tmp).glob("voice-reference*")), [])
            finally:
                server.shutdown()
                server.server_close()

    @unittest.skipIf(sys.platform == "win32", "necesita enlaces simbólicos")
    def test_mac_desktop_icon_opens_the_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "Desktop").mkdir()
            launcher = home / "con espacio" / "seamless-driver.command"
            for _ in range(2):  # reinstalar no falla
                bundle = install_portable.mac_shortcuts(launcher, home)
            self.assertEqual((home / "Desktop" / "Seamless Driver.app").resolve(), bundle.resolve())
            self.assertIn(f"'{launcher}'", (bundle / "Contents/MacOS/seamless-driver").read_text())
            self.assertTrue((bundle / "Contents/Resources/icon.icns").is_file())

    def test_windows_shortcut_receives_paths_through_environment(self):
        with mock.patch.object(install_portable.subprocess, "run") as run:
            install_portable.windows_shortcuts(Path("C:/a b/seamless-driver.cmd"))
        env = run.call_args.kwargs["env"]
        self.assertTrue(env["SD_ICON"].endswith("seamless-driver.ico"))
        self.assertTrue(Path(env["SD_ICON"]).is_file())


class CaptionTests(unittest.TestCase):
    def test_fragments_of_one_speaker_are_one_caption(self) -> None:
        turns = [
            {"side": "a", "ts": 0, "translated_text": "Hi", "status": "done"},
            {"side": "b", "ts": 1, "translated_text": "Sí,", "status": "done"},
            {"side": "b", "ts": 4, "translated_text": "claro", "status": "done"},
            {"side": "b", "ts": 40, "translated_text": "Adiós", "status": "done"},
            {"side": "b", "ts": 41, "translated_text": "", "status": "cancelled"},
        ]
        groups = seamless_driver.caption_groups(turns)
        self.assertEqual([len(group) for group in groups], [1, 2, 1])
        self.assertEqual(seamless_driver.caption_text(groups[1], "translated_text", 99), "Sí, claro")

    def test_long_captions_keep_the_end(self) -> None:
        self.assertEqual(seamless_driver.clip_tail("uno dos tres cuatro", 10), "… cuatro")


class InterfaceLanguageTests(unittest.TestCase):
    def test_autocomplete_ranks_code_then_prefix_and_ignores_accents(self):
        labels = ["Alemán (deu)", "Francés (fra)", "Afrikáans (afr)"]
        self.assertEqual(i18n.matches(labels, "fra")[0], 1)
        self.assertEqual(i18n.matches(labels, "aleman"), [0])
        self.assertEqual(i18n.matches(labels, "zzz"), [])
        self.assertEqual(i18n.matches(labels, ""), [0, 1, 2])

    def test_english_keeps_the_placeholders_of_spanish(self):
        for spanish, english in i18n.EN.items():
            self.assertEqual(sorted(re.findall(r"\{\d\}", spanish)),
                             sorted(re.findall(r"\{\d\}", english)), spanish)
        self.assertEqual(validate_config({})["ui_language"], "auto")
        with self.assertRaises(ValueError):
            validate_config({"ui_language": "fr"})

    def test_web_receives_the_saved_language(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp) / "c.json")
            store.update({"ui_language": "en"})
            server = daemon.create_server("127.0.0.1", 0, store=store, bridge=mock.Mock())
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/api/i18n.js"
                with urllib.request.urlopen(url, timeout=5) as reply:
                    self.assertIn(b'"setting": "en"', reply.read())
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
