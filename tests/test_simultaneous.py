"""Modo simultáneo: qué se puede decir ya y cómo lo recorre el puente."""
import queue
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from seamless_driver import i18n
from seamless_driver.audio import bridge as audio_bridge
from seamless_driver.audio.bridge import AudioBridge, LiveSegmenter, pcm16_to_wav
from seamless_driver.core.config import ConfigStore, validate_config
from seamless_driver.engines import local, simultaneous
from seamless_driver.engines.local import LiveStep, clone_problem
from seamless_driver.engines.local_worker import LocalModels, LocalWorker

ECHO = lambda text, spoken: spoken + text.split()[len(spoken):]  # noqa: E731


def step(text, state=None, final=False, min_words=1, translate=ECHO, seconds=None):
    words = text.split()
    times = [index * 0.5 for index in range(len(words))]
    return simultaneous.advance(words, times, seconds or len(words) * 0.5, state, final=final,
                                min_words=min_words, translate=translate)


class AdvanceTests(unittest.TestCase):
    def test_tokens_become_words_with_their_start(self):
        self.assertEqual(simultaneous.words_with_times([" H", "ola", ",", " bu", "enas"], [0, .2, .3, .5, .6]),
                         (["Hola,", "buenas"], [0, .5]))

    def test_a_number_is_its_own_word(self):
        self.assertEqual(simultaneous.words_with_times([" año", " ", "2", "0", "."], [0, .2, .3, .4, .5]),
                         (["año", "20."], [0, .3]))

    def test_long_sentence_is_not_cut_behind_what_was_said(self):
        words = "Today, we need to send all the documents".split()
        state = {"heard": words, "spoken": words[:6], "draft": words, "covered": 8}
        result = step(" ".join(words), state, seconds=16)
        self.assertEqual((result["say"], result["state"]["heard"]), ("the documents", []))

    def test_a_changed_reading_does_not_cut_behind_what_was_said(self):
        words = "Today, we need to send all the documents".split()
        state = {"heard": words, "spoken": words[:6], "draft": words, "covered": 8}
        changed = "Today, we want to send all the documents"
        result = step(changed, state, seconds=16)
        self.assertEqual((result["closed"], result["say"], result["state"]["covered"]), (False, "", 8))
        again = step(changed, result["state"], seconds=16.6)
        self.assertEqual((again["closed"], again["state"]["heard"]), (True, []))
        # Un punto nuevo dentro de lo ya dicho tampoco parte la frase ahí.
        dotted = step("Today. We need to send all the documents", state, seconds=16)
        self.assertEqual((dotted["say"], dotted["state"]["heard"]), ("the documents", []))

    def test_same_language_keeps_what_was_heard(self):
        self.assertEqual(LocalModels(Path("x")).translate_open("I cannot help today", ["I", "can", "help"], "en", "en", ""),
                         ["I", "can", "help", "today"])

    def test_nothing_is_said_until_two_readings_agree(self):
        first = step("uno dos tres cuatro cinco")
        self.assertEqual((first["say"], first["closed"]), ("", False))
        second = step("Uno, dos tres cuatro cinco seis", first["state"])
        self.assertEqual(second["say"], "")  # primera traducción: aún no hay con qué compararla
        third = step("uno dos tres cuatro cinco seis siete", second["state"])
        self.assertEqual(third["say"].split()[1:], ["dos", "tres", "cuatro"])

    def test_words_already_said_are_kept_when_the_reading_changes(self):
        state = {"heard": "a b c d e f".split(), "spoken": ["a", "b"], "draft": "a b c d e f".split()}
        result = step("a b x d e f", state, final=True)
        self.assertEqual((result["say"], result["translated_text"]), ("x d e f", "a b x d e f"))

    def test_full_text_is_said_exactly_once(self):
        text = "hola a todos y gracias. hoy vamos a ver la campaña de este año. es corta."
        words, state, start, said = text.split(), None, 0, []
        for size in range(1, len(words) + 1):
            result = step(" ".join(words[start:size]), state)
            state, said = result["state"], said + result["say"].split()
            if result["closed"]:
                start += round((result["cut_s"] + 0.08) / 0.5)
        while True:
            result = step(" ".join(words[start:]), state, final=True)
            state, said = result["state"], said + result["say"].split()
            start += round((result["cut_s"] + 0.08) / 0.5)
            if not result["more"]:
                break
        self.assertEqual(" ".join(said), text)

    def test_a_full_stop_at_the_edge_of_the_audio_is_not_an_ending(self):
        state = {"heard": "vamos a organizar la.".split()}
        self.assertFalse(step("vamos a organizar la.", state)["closed"])
        closed = step("vamos a organizar. la campaña", {"heard": "vamos a organizar. la campaña".split()})
        self.assertTrue(closed["closed"])
        self.assertEqual(closed["source_text"], "vamos a organizar.")
        self.assertAlmostEqual(closed["cut_s"], 1.42)
        self.assertEqual(closed["state"]["heard"], ["la", "campaña"])

    def test_endless_sentence_is_closed_at_a_comma(self):
        text = "uno dos, tres cuatro"
        self.assertEqual(step(text, {"heard": text.split()}, seconds=16)["source_text"], "uno dos,")

    def test_small_groups_wait_for_more_words(self):
        state = {"heard": "a b c d e".split(), "draft": "a b c d e".split()}
        self.assertEqual(step("a b c d e", state, min_words=4)["say"], "")
        self.assertEqual(step("a b c d e", state, min_words=3)["say"], "a b c")

    def test_silence_says_nothing(self):
        self.assertEqual(step("", final=True, seconds=1)["say"], "")


class SameLanguageTests(unittest.TestCase):
    def test_warmup_does_not_ask_for_a_translator(self):
        worker = LocalWorker(Path("sin-modelos"))
        worker.models = mock.Mock(loaded=["parakeet"])
        worker.handle({"cmd": "warmup", "source": "en", "target": "en", "asr": "parakeet", "tts": "piper"})
        worker.models._translators.assert_not_called()
        worker.models._piper.assert_called_once_with("en")


class LiveSegmenterTests(unittest.TestCase):
    def setUp(self):
        self.vad = LiveSegmenter(threshold=.01, silence_ms=100, min_utterance_ms=100)

    def test_voice_is_delivered_as_it_arrives_and_without_loss(self):
        loud, quiet = b"\0\x10" * 320, b"\0\0" * 320
        parts = [self.vad.follow(loud, .1) for _ in range(500)]
        self.assertEqual(b"".join(pcm for pcm, _ in parts), loud * 500)
        self.assertFalse(any(ended for _, ended in parts))
        self.assertEqual(sum(ended for _, ended in (self.vad.follow(quiet, 0) for _ in range(20))), 1)

    def test_a_click_delivers_nothing(self):
        parts = [self.vad.follow(b"\0\0" * 320, .1 if n < 2 else 0) for n in range(20)]
        self.assertEqual(set(parts), {(b"", False)})


class LiveBridgeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = ConfigStore(Path(folder.name) / "config.json")
        self.engine = mock.Mock()
        self.bridge = AudioBridge(self.store, pipeline=lambda: self.engine)
        self.output = mock.Mock()
        self.bridge._playbacks = {"a": self.output, "b": self.output}

    def follow(self, turn, final, side="a"):
        return self.bridge._follow_step(threading.Event(), side, turn, 0, final, 10.0, 0.0)

    def test_sentence_grows_then_closes_and_the_rest_is_kept(self):
        audio = b"\1\0" * 16000
        def reply(_wav, **kwargs):
            if kwargs["state"] is None:
                return LiveStep("Hola a", "", state={"heard": ["Hola", "a"]})
            kwargs["on_audio"](pcm16_to_wav(audio))
            return LiveStep("Hola a todos.", "Hello all.", closed=True, cut_s=.25, state={"heard": ["Hoy"]})
        self.engine.follow.side_effect = reply
        turn = self.follow(audio_bridge._LiveTurn(audio=audio), False)
        shown = self.bridge.snapshot()["turns"][0]
        self.assertEqual((shown["source_text"], shown["live"], shown["status"]), ("Hola a", True, "processing"))
        rest = self.follow(turn, False)
        shown = self.bridge.snapshot()["turns"][0]
        self.assertEqual((shown["translated_text"], shown["live"], shown["status"]), ("Hello all.", False, "done"))
        self.assertEqual((len(rest.audio), rest.event_id, rest.state), (24000, None, {"heard": ["Hoy"]}))
        self.output.enqueue.assert_called_once()

    def test_end_of_speech_translates_every_sentence_left(self):
        self.engine.follow.side_effect = [
            LiveStep("Uno.", "One.", closed=True, more=True, cut_s=.5, state={"heard": ["Dos."]}),
            LiveStep("Dos.", "Two.", closed=True, cut_s=.5, state={"heard": []})]
        self.follow(audio_bridge._LiveTurn(audio=b"\1\0" * 16000), True, side="b")
        self.assertEqual([t["translated_text"] for t in self.bridge.snapshot()["turns"]], ["One.", "Two."])
        first = self.engine.follow.call_args_list[0].kwargs
        self.assertEqual((first["source_lang"], first["target_lang"], first["clone"]), ("eng", "spa", False))

    def test_loop_reads_everything_that_is_waiting_and_ends(self):
        seen, live, stopped = [], queue.Queue(), threading.Event()
        def reply(wav, **kwargs):
            seen.append((len(wav) - 44, kwargs["final"]))
            if kwargs["final"]:
                stopped.set()
            return LiveStep("Hola", "Hi" if kwargs["final"] else "", closed=kwargs["final"], state={"heard": ["Hola"]})
        self.engine.follow.side_effect = reply
        for _ in range(50):
            live.put((0, b"\1\0" * 320, False, 1.0))
        live.put((0, b"", True, 2.0))
        self.bridge._follow_loop(stopped, "a", live)
        self.assertEqual(seen, [(32000, True)])

    def test_interruption_cancels_the_open_sentence(self):
        def reply(_wav, **kwargs):
            self.bridge._epochs["b"] += 1
            kwargs["on_audio"](b"wav")
        self.engine.follow.side_effect = reply
        turn = self.follow(audio_bridge._LiveTurn(audio=b"\1\0" * 16000), False, side="b")
        self.assertEqual((turn.audio, self.bridge.snapshot()["turns"][0]["status"]), (b"", "cancelled"))
        self.output.enqueue.assert_not_called()

    def test_first_words_after_an_interruption_are_kept(self):
        live, stopped, heard = queue.Queue(), threading.Event(), []
        def reply(wav, **kwargs):
            heard.append(wav[44:46])
            if len(heard) == 1:
                self.bridge._epochs["b"] = 1
                for part, ended in ((b"\2\0", False), (b"\3\0", True)):
                    live.put((1, part * 320, ended, 2.0))
                raise RuntimeError("interrumpido")
            threading.Timer(.05, stopped.set).start()
            return LiveStep("Hola", "Hi", closed=True, state={"heard": []})
        self.engine.follow.side_effect = reply
        for _ in range(30):
            live.put((0, b"\1\0" * 320, False, 1.0))
        self.bridge._follow_loop(stopped, "b", live)
        self.assertEqual(heard, [b"\1\0", b"\2\0"])
        self.assertEqual([t["status"] for t in self.bridge.snapshot()["turns"]], ["cancelled", "done"])

    def test_stopping_closes_the_open_sentence(self):
        live, stopped = queue.Queue(), threading.Event()
        def reply(_wav, **_kwargs):
            threading.Timer(.05, stopped.set).start()
            return LiveStep("Hola a", state={"heard": ["Hola", "a"]})
        self.engine.follow.side_effect = reply
        for _ in range(30):
            live.put((0, b"\1\0" * 320, False, 1.0))
        self.bridge._follow_loop(stopped, "a", live)
        self.assertFalse(self.bridge.snapshot()["turns"][0]["live"])

    def test_a_settings_change_waits_for_the_next_sentence(self):
        self.engine.follow.return_value = LiveStep("Hola", state={"heard": ["Hola"]})
        turn = self.follow(audio_bridge._LiveTurn(audio=b"\1\0" * 16000), False)
        self.store.update({"language_b": "fra"})
        self.follow(turn, False)
        self.assertEqual(self.engine.follow.call_args.kwargs["target_lang"], "eng")

    def test_unread_audio_is_bounded(self):
        live = queue.Queue(maxsize=2)
        for part in (b"1", b"2", b"3"):
            self.bridge._put_live("a", live, part, False)
        self.assertEqual([live.get_nowait()[1] for _ in range(2)], [b"2", b"3"])

    def test_service_notices_are_translated(self):
        previous = i18n.current()
        self.addCleanup(i18n.set_language, previous)
        i18n.set_language("en")
        self.assertEqual(i18n.notice("No se mejora lo que dices: solo se puede en español e inglés."),
                         "What you say is not being improved: only Spanish and English are supported.")
        cfg = {"voice_reference": "x.wav", "voice_transcript": "hola", "language_a": "spa"}
        with mock.patch("seamless_driver.engines.local.validate_reference"), \
             mock.patch("seamless_driver.engines.local.present", return_value=set()), \
             mock.patch("seamless_driver.engines.local.catalog.needed", return_value=[]):
            reason = clone_problem(cfg, "tur")
        self.assertEqual(i18n.notice("No se usó tu voz: " + reason),
                         "Your voice was not used: NeuTTS Mini does not support this language: es")
        for text in (audio_bridge.LIVE_FALLBACK, audio_bridge.LIVE_LATE):
            self.assertNotEqual(i18n.notice(text), text)

    def test_engine_error_is_shown(self):
        self.engine.follow.side_effect = local.LocalPipelineError("sin modelo")
        self.follow(audio_bridge._LiveTurn(audio=b"\1\0" * 16000), False)
        snapshot = self.bridge.snapshot()
        self.assertFalse(snapshot["turns"][0]["live"])
        self.assertEqual((snapshot["turns"][0]["error"], snapshot["sides"]["a"]["error"]), ("sin modelo",) * 2)

    def test_it_is_off_by_default_and_needs_parakeet(self):
        cfg = validate_config({})
        self.assertFalse(cfg["simultaneous"])
        for engine, ready in (("parakeet", True), ("whisper-base", False)):
            with mock.patch.object(local, "plan", return_value={"asr": engine}):
                self.assertEqual(local.simultaneous_ready(cfg, "spa", "eng"), ready)


if __name__ == "__main__":
    unittest.main()
