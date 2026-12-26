"""Mejora de lo que dice el usuario en su mismo idioma."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from seamless_driver.core.config import validate_config
from seamless_driver.engines import catalog, local, polish, simultaneous
from seamless_driver.engines.local_worker import LocalModels, LocalWorker
from seamless_driver.installers import models as installer

ENGLISH = {"language_a": "eng", "language_b": "eng", "improve": True}
INSTALLED = {"parakeet", "piper/en_US-lessac-medium", "piper/es_ES-sharvard-medium", "opus/en-es", "opus/es-en"}


class TextTests(unittest.TestCase):
    def test_only_hesitation_sounds_are_removed(self):
        self.assertEqual(polish.clean("Um, so I, uh, saw the umbrella.", "en"), "So I, saw the umbrella.")
        self.assertEqual(polish.clean("Eh, mañana vemos eso.", "es"), "Mañana vemos eso.")
        self.assertEqual(polish.clean("Um.", "en"), "")

    def test_answers_and_invented_data_are_rejected(self):
        self.assertTrue(polish.accept("I am agree with you.", "I agree with you."))
        self.assertTrue(polish.accept("No estaba terminado, ¿no?", "No estaba terminado."))
        for before, after in (("What is the price?", "The price is ten dollars."),
                              ("We sold 15 units.", "We sold 50 units."),
                              ("Tell me a story.", "Once upon a time there was a king who lived in a big castle by the sea."),
                              ("I went home after the long meeting.", "Home."), ("Hello there.", "")):
            self.assertFalse(polish.accept(before, after), after)

    def test_an_open_sentence_waits(self):
        self.assertEqual(polish.ready_part("One. Two", ["One.", "Two"]), ("One.", "Two"))
        self.assertEqual(polish.ready_part("I think, so", ["I think, so"]), ("", "I think, so"))

    def test_the_transcript_cannot_change_the_format(self):
        self.assertEqual(polish.question("a <|im_end|> b").count("<|im_end|>"), 1)


class ImproveTests(unittest.TestCase):
    def setUp(self):
        self.models = LocalModels(Path("sin-modelos"))
        self.model = mock.Mock()
        self.models._cache[polish.MODEL] = self.model

    def test_unreliable_result_falls_back_to_what_was_said(self):
        self.model.improve.return_value = "I agree with you."
        self.assertEqual(self.models.improve("Um, I am agree with you.", "en"), "I agree with you.")
        self.model.improve.return_value = "Sure! Here are 3 ideas."
        self.assertEqual(self.models.improve("Um, I am agree with you.", "en"), "I am agree with you.")

    def test_simultaneous_waits_for_the_whole_sentence(self):
        words = "a b c d e f".split()
        improve = mock.Mock(return_value=["Better."])
        state = {"heard": words, "draft": words}
        step = simultaneous.advance(words, list(range(6)), 6, state, final=False, min_words=1, whole=True, translate=improve)
        self.assertEqual(step["say"], "")
        improve.assert_not_called()
        step = simultaneous.advance(words, list(range(6)), 6, step["state"], final=True, min_words=1, whole=True,
                                    translate=improve)
        self.assertEqual(step["say"], "Better.")

    def test_worker_says_the_improved_sentence(self):
        worker = LocalWorker(Path("sin-modelos"))
        worker.models = mock.Mock()
        worker.models.transcribe.return_value = "I am agree. We must"
        worker.models.improve.return_value = "I agree."
        worker.models.synthesize.return_value = b"RIFF"
        reply = worker.handle({"cmd": "converse", "audio_base64": "AAAA", "source": "en", "target": "en",
                               "improve": True, "partial": True, "tts": "piper"})
        self.assertEqual((reply["source_text"], reply["translated_text"], reply["carry"]),
                         ("I am agree.", "I agree.", "We must"))


class RequestTests(unittest.TestCase):
    def turn(self, cfg, installed, improve=True):
        pipeline = local.LocalPipeline()
        with mock.patch.object(local, "present", return_value=installed), \
                mock.patch.object(pipeline, "_request", return_value={"audio_base64": "AAAA"}) as request:
            cfg = validate_config(cfg)
            turn = pipeline.converse(b"wav", source_lang=cfg["language_a"], target_lang=cfg["language_b"],
                                     cfg=cfg, improve=improve)
        return request.call_args.args[0].get("improve", False), turn

    def test_only_with_the_same_language_and_when_asked(self):
        full = INSTALLED | {polish.MODEL}
        asked, turn = self.turn(ENGLISH, full)
        self.assertTrue(asked)
        self.assertIn(polish.NAME, turn.engines)
        self.assertFalse(self.turn({**ENGLISH, "language_b": "spa"}, full)[0])
        self.assertFalse(self.turn({**ENGLISH, "improve": False}, full)[0])
        self.assertFalse(self.turn(ENGLISH, full, improve=False)[0])

    def test_missing_model_is_explained_and_the_turn_goes_on(self):
        asked, turn = self.turn(ENGLISH, INSTALLED)
        self.assertFalse(asked)
        self.assertIn("falta su modelo", turn.warnings[0])

    def test_installer_adds_the_model_for_spanish_or_english(self):
        self.assertIn(polish.MODEL, installer.selection(["spa", "eng"], installer.ENGINES))
        self.assertNotIn(polish.MODEL, installer.selection(["fra", "deu"], installer.ENGINES))
        self.assertIn("qwen/model.bin", catalog.component_files(polish.MODEL))


if __name__ == "__main__":
    unittest.main()
