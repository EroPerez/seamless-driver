#!/usr/bin/env python3
"""Proceso que ejecuta los modelos locales de Seamless Driver.

Corre con el Python del entorno privado (``venv/``) y carga cada modelo la
primera vez que se usa:

* Voz a texto: Parakeet v3 o TinyASR (onnx-asr), o Whisper (faster-whisper).
  También puede pedírselo a la app Hex, por 127.0.0.1.
* Traducción: Opus-MT o paquetes de Argos Translate (CTranslate2).
* Mejora de la frase en el mismo idioma: Qwen2.5 (CTranslate2).
* Texto a voz: Piper o NeuTTS Mini.

Habla por stdin/stdout con líneas JSON para que el servicio (que usa el Python
del sistema) no necesite estas dependencias. No se conecta a Internet.
"""

from __future__ import annotations

import os
import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

# Antes de importar ninguna librería: ni telemetría ni descargas.
os.environ.update(NEUTTS_TELEMETRY="0", DO_NOT_TRACK="1", HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")

import argparse
import base64
import io
import json
import re
import sys
import time
import wave
from pathlib import Path
from typing import Any, Callable, Iterator

from seamless_driver.engines import catalog, hex, polish, simultaneous

# Las librerías pueden escribir avisos en stdout; el original se reserva para
# el protocolo JSON.
_PROTOCOL_OUT = None

RATE = 16000
THREADS = max(1, min(8, os.cpu_count() or 4))
HEX_TIMEOUT = 15.0  # más el doble de lo que dura el audio
HEX_LOAD_TIMEOUT = 90.0
NEUTTS_LIMIT = 220  # caracteres; cada llamada a NeuTTS habla como mucho 30 s


class WorkerError(RuntimeError):
    """Error explicable para devolver al proceso principal."""


def wav_to_float32(audio: bytes) -> Any:
    """Convierte un audio a numpy float32 mono a 16 kHz."""
    import numpy as np

    try:
        with wave.open(io.BytesIO(audio), "rb") as reader:
            channels = reader.getnchannels()
            rate = reader.getframerate()
            plain = reader.getsampwidth() == 2 and reader.getcomptype() == "NONE"
            frames = reader.readframes(reader.getnframes())
    except (wave.Error, EOFError):
        plain = False
    if not plain:  # MP3, M4A, OGG, WAV de 24 bits…
        from faster_whisper import decode_audio

        try:
            samples = decode_audio(io.BytesIO(audio), sampling_rate=RATE)
        except Exception as exc:
            raise WorkerError("No se puede leer ese archivo de audio.") from exc
        if not len(samples):
            raise WorkerError("El audio recibido está vacío.")
        return samples
    if not frames or rate <= 0 or channels <= 0:
        raise WorkerError("El audio recibido está vacío.")
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        usable = (len(samples) // channels) * channels
        samples = samples[:usable].reshape(-1, channels).mean(axis=1)
    if rate != RATE and len(samples) > 1:
        count = max(1, int(round(len(samples) * RATE / rate)))
        old_axis = np.linspace(0.0, 1.0, len(samples), endpoint=False)
        new_axis = np.linspace(0.0, 1.0, count, endpoint=False)
        samples = np.interp(new_axis, old_axis, samples).astype(np.float32)
    return np.ascontiguousarray(samples, dtype=np.float32)


def pcm16_to_wav(pcm: bytes, rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(int(rate))
        writer.writeframes(pcm)
    return buffer.getvalue()


def float32_to_wav(samples: Any) -> bytes:
    import numpy as np

    return pcm16_to_wav((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes(), RATE)


def split_sentences(text: str, limit: int = 400) -> list[str]:
    """Divide en frases; una frase más larga que ``limit`` se corta por palabras."""
    result: list[str] = []
    for sentence in re.split(r"(?<=[.!?…])\s+|(?<=[。！？])|\n+", text):
        rest = sentence.strip()
        while len(rest) > limit:
            cut = rest.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            result.append(rest[:cut].strip())
            rest = rest[cut:].strip()
        if rest:
            result.append(rest)
    return result


def join_fragments(before: str, after: str, language: str) -> str:
    """Une dos trozos de una frase: el reconocedor cierra cada uno como si acabara ahí."""
    if not before or not after:
        return before or after
    if language in ("zh", "ja"):
        return before.rstrip("。.") + after
    word = after.split()[0]
    if before.endswith((".", "…")):
        before = before.rstrip(".…")
        # En alemán los nombres van en mayúscula; las siglas, en todos.
        if language != "de" and word[1:].islower():
            after = after[0].lower() + after[1:]
    return f"{before} {after}"


# Conjunciones ante las que se puede partir una frase sin cambiar su sentido.
# En alemán, chino y japonés basta la puntuación.
JOINTS = {
    "es": "porque|pero|aunque|mientras|así que", "en": "because|but|although|while|so that",
    "fr": "parce que|mais|puisque|pendant que", "pt": "porque|mas|embora|enquanto",
    "it": "perché|però|mentre|anche se",
}


def split_ready(text: str, waited: bool, language: str = "") -> tuple[str, str]:
    """Separa lo que ya se puede traducir del final que aún no está completo."""
    if text.endswith(("?", "!", "？", "！")):
        return text, ""
    sentences = split_sentences(text, len(text) or 1)
    if len(sentences) > 1:
        return " ".join(sentences[:-1]), sentences[-1]
    joints = rf"|\s(?=(?:{JOINTS[language]})\s)" if language in JOINTS else ""
    for match in reversed(list(re.finditer(r"[,;:]\s|[，、；]" + joints, text))):
        clause, rest = text[:match.end()].strip(), text[match.end():].strip()
        if rest and (len(clause.split()) >= 3 or (" " not in clause and len(clause) >= 10)):
            return clause, rest
    # Una frase muy larga no espera más de un fragmento.
    return (text, "") if waited else ("", text)


class ArgosPackage:
    """Un paquete de Argos Translate, con su mismo tokenizador."""

    def __init__(self, folder: Path, source: str, target: str) -> None:
        import ctranslate2

        self.translator = ctranslate2.Translator(
            str(folder / "model"), device="cpu", compute_type="int8", intra_threads=min(4, THREADS))
        prefix = json.loads((folder / "metadata.json").read_text(encoding="utf-8")).get("target_prefix")
        self.prefix = [prefix] if prefix else None
        self.pieces = None
        if (folder / "sentencepiece.model").is_file():
            import sentencepiece

            self.pieces = sentencepiece.SentencePieceProcessor(model_file=str(folder / "sentencepiece.model"))
        else:
            from sacremoses import MosesDetokenizer, MosesPunctNormalizer, MosesTokenizer
            from subword_nmt.apply_bpe import BPE

            self.normalizer = MosesPunctNormalizer(source)
            self.tokenizer = MosesTokenizer(source)
            self.detokenizer = MosesDetokenizer(target)
            with (folder / "bpe.model").open(encoding="utf-8") as codes:
                self.bpe = BPE(codes)

    def encode(self, sentence: str) -> list[str]:
        if self.pieces is not None:
            return self.pieces.encode(sentence, out_type=str)
        words = " ".join(self.tokenizer.tokenize(self.normalizer.normalize(sentence)))
        return self.bpe.segment_tokens(words.split(" "))

    def decode(self, tokens: list[str]) -> str:
        if self.pieces is not None:
            return self.pieces.decode_pieces(tokens).replace("▁", " ").replace("_", " ").strip()
        return self.detokenizer.detokenize(" ".join(tokens).replace("@@ ", "").split(" ")).strip()

    def translate(self, sentences: list[str]) -> list[str]:
        output = self.translator.translate_batch(
            [self.encode(sentence) for sentence in sentences],
            target_prefix=[self.prefix] * len(sentences) if self.prefix else None,
            replace_unknowns=True, beam_size=4, length_penalty=0.2, max_decoding_length=512)
        skip = len(self.prefix or ())
        return [self.decode(item.hypotheses[0][skip:]) for item in output]

    def continue_from(self, sentence: str, spoken: str) -> str:
        """Traduce la frase entera empezando por lo que ya se ha dicho."""
        start = [*(self.prefix or ()), *(self.encode(spoken) if spoken else ())]
        output = self.translator.translate_batch(
            [self.encode(sentence)], target_prefix=[start] if start else None,
            replace_unknowns=True, beam_size=2, length_penalty=0.2, max_decoding_length=512)
        return self.decode(output[0].hypotheses[0][len(self.prefix or ()):])


class OpusModel:
    def __init__(self, folder: Path) -> None:
        import ctranslate2
        import sentencepiece

        self.translator = ctranslate2.Translator(
            str(folder / "ct2"), device="cpu", compute_type="int8", intra_threads=min(4, THREADS))
        self.source = sentencepiece.SentencePieceProcessor(model_file=str(folder / "source.spm"))
        self.target = sentencepiece.SentencePieceProcessor(model_file=str(folder / "target.spm"))

    def translate(self, sentences: list[str]) -> list[str]:
        output = self.translator.translate_batch(
            [self.source.encode(sentence, out_type=str) for sentence in sentences],
            beam_size=2, max_decoding_length=512)
        return [self.target.decode(item.hypotheses[0]).strip() for item in output]

    def continue_from(self, sentence: str, spoken: str) -> str:
        """Traduce la frase entera empezando por lo que ya se ha dicho."""
        output = self.translator.translate_batch(
            [self.source.encode(sentence, out_type=str)],
            target_prefix=[self.target.encode(spoken, out_type=str)] if spoken else None,
            beam_size=2, max_decoding_length=512)
        return self.target.decode(output[0].hypotheses[0]).strip()


class Polisher:
    """Corrige y reformula una frase en su mismo idioma."""

    def __init__(self, folder: Path) -> None:
        import ctranslate2
        from tokenizers import Tokenizer

        self.model = ctranslate2.Generator(
            str(folder), device="cpu", compute_type="int8", intra_threads=min(4, THREADS))
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))

    def _tokens(self, text: str) -> list[str]:
        return self.tokenizer.encode(text, add_special_tokens=False).tokens

    def improve(self, text: str, language: str) -> str:
        output = self.model.generate_batch(
            [self._tokens(polish.question(text))], static_prompt=self._tokens(polish.instructions(language)),
            cache_static_prompt=True, include_prompt_in_result=False, sampling_topk=1,
            max_length=polish.MAX_TOKENS, end_token=["<|im_end|>"])[0].sequences_ids[0]
        # Cortada por longitud: no es la frase entera.
        return "" if len(output) >= polish.MAX_TOKENS else self.tokenizer.decode(output).strip()


class LocalModels:
    """Carga perezosa de los modelos. Solo hay un motor de voz a texto en memoria a la vez."""

    def __init__(self, models_dir: Path) -> None:
        self.models_dir = models_dir
        # De un solo motor; TinyASR puede tener cargado un paquete por idioma.
        self._asr: dict[str, Any] = {}
        self._cache: dict[str, Any] = {}
        self._cloned: tuple | None = None
        self.hex = hex.HexClient()

    @property
    def loaded(self) -> list[str]:
        return [*self._asr, *self._cache]

    def _load(self, name: str, build: Callable[[], Any]) -> Any:
        missing = [path for path in catalog.component_files(name) if not (self.models_dir / path).is_file()]
        if missing:
            raise WorkerError(f"Falta el modelo {name} ({missing[0]}). Repite la instalación para descargarlo.")
        try:
            return build()
        except ImportError as exc:
            raise WorkerError(f"Falta una dependencia del modelo {name}: {exc}. Repite la instalación.") from exc
        except Exception as exc:
            raise WorkerError(f"No se pudo cargar el modelo {name}: {exc}") from exc

    def _cached(self, name: str, build: Callable[[], Any]) -> Any:
        if name not in self._cache:
            self._cache[name] = self._load(name, build)
        return self._cache[name]

    # -- voz a texto ----------------------------------------------------------

    def _recognizer(self, name: str) -> Any:
        if name in self._asr:
            return self._asr[name]
        engine = name.split("/")[0]
        folder = str(self.models_dir / name)

        def build() -> Any:
            if engine == "parakeet":
                import onnx_asr

                return onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", folder, quantization="int8")
            if engine == "tinyasr":
                import onnx_asr

                return onnx_asr.load_model("tinyasr", folder, quantization="int4")
            from faster_whisper import WhisperModel

            return WhisperModel(folder, device="cpu", compute_type="int8", local_files_only=True,
                                cpu_threads=THREADS)

        if any(other.split("/")[0] != engine for other in self._asr):
            self._asr = {}  # libera el motor anterior antes de cargar otro
        self._asr[name] = self._load(name, build)
        return self._asr[name]

    def transcribe(self, audio: bytes, language: str, engine: str, vocabulary: str = "") -> str:
        samples = wav_to_float32(audio)
        name = catalog.recognizer(engine, language)
        if not name:
            raise WorkerError(f"El motor {engine} no admite el idioma «{language}».")
        model = self._recognizer(name)
        try:
            if engine == "tinyasr":
                parts = [model.recognize(piece, sample_rate=RATE, language=language)
                         for piece in self._pieces(samples)]
            elif engine == "parakeet":
                parts = [model.recognize(piece, sample_rate=RATE) for piece in self._pieces(samples)]
            else:
                segments, _info = model.transcribe(
                    samples, language=language, beam_size=1, condition_on_previous_text=False,
                    temperature=0.0, vad_filter=len(samples) > 30 * RATE, without_timestamps=True,
                    hotwords=vocabulary or None)
                parts = [segment.text for segment in segments]
        except Exception as exc:
            raise WorkerError(f"Error en el reconocimiento de voz: {exc}") from exc
        return " ".join(" ".join(parts).split())

    def transcribe_hex(self, audio: bytes, language: str, model: str) -> str:
        samples = wav_to_float32(audio)
        # Hasta 30 s, Hex usa el modelo que ya tiene cargado para dictar.
        parts = [self.hex.transcribe(float32_to_wav(piece), language, model,
                                     timeout=HEX_TIMEOUT + 2 * len(piece) / RATE)
                 for piece in self._pieces(samples)]
        return " ".join(" ".join(parts).split())

    def warm_hex(self, language: str, model: str, keep: bool) -> None:
        """Carga el modelo en Hex y, salvo con ``keep``, libera el reconocedor propio."""
        self.hex.forget_failure()
        self.hex.transcribe(pcm16_to_wav(bytes(2 * RATE), RATE), language, model, timeout=HEX_LOAD_TIMEOUT)
        if not keep:
            self._asr = {}

    @staticmethod
    def _pieces(samples: Any) -> Iterator[Any]:
        """Parakeet y TinyASR leen el audio de una vez: los archivos largos se cortan en los silencios."""
        if len(samples) <= 30 * RATE:
            yield samples
            return
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        for item in get_speech_timestamps(samples, VadOptions(max_speech_duration_s=25)):
            yield samples[item["start"]:item["end"]]

    def listen(self, audio: bytes) -> tuple[list[str], list[float], float]:
        """Palabras de una frase abierta, cuándo empieza cada una y duración del audio."""
        samples = wav_to_float32(audio)
        try:
            heard = self._recognizer("parakeet").with_timestamps().recognize(samples, sample_rate=RATE)
        except WorkerError:
            raise
        except Exception as exc:
            raise WorkerError(f"Error en el reconocimiento de voz: {exc}") from exc
        words, times = simultaneous.words_with_times(heard.tokens or [], heard.timestamps or [])
        return words, times, len(samples) / RATE

    # -- traducción -----------------------------------------------------------

    def _translators(self, engine: str, source: str, target: str) -> list[Any]:
        if engine == "opus":
            name = f"opus/{source}-{target}"
            return [self._cached(name, lambda: OpusModel(self.models_dir / f"{source}-{target}"))]
        result = []
        for name in catalog.argos_route(source, target):
            pair = name.removeprefix("argos/").split("_")
            result.append(self._cached(name, lambda n=name, p=pair: ArgosPackage(self.models_dir / n, *p)))
        return result

    def translate(self, text: str, source: str, target: str, engine: str) -> str:
        sentences = split_sentences(text)
        if not sentences:
            raise WorkerError("No hay texto que traducir.")
        for model in self._translators(engine, source, target):
            try:
                sentences = model.translate(sentences)
            except Exception as exc:
                raise WorkerError(f"Error traduciendo: {exc}") from exc
        translated = " ".join(sentence for sentence in sentences if sentence)
        if not translated:
            raise WorkerError("La traducción devolvió un texto vacío.")
        return translated

    def _polisher(self) -> Any:
        return self._cached(polish.MODEL, lambda: Polisher(self.models_dir / polish.MODEL))

    def improve(self, text: str, language: str) -> str:
        """La misma frase, corregida y más natural; si la mejora no es fiable, la original."""
        plain = polish.clean(text, language)
        if len(plain.split()) < 3:
            return plain
        try:
            better = self._polisher().improve(plain, language)
        except WorkerError:
            raise
        except Exception as exc:
            raise WorkerError(f"Error mejorando la frase: {exc}") from exc
        return better if polish.accept(plain, better) else plain

    def translate_open(self, text: str, spoken: list[str], source: str, target: str, engine: str) -> list[str]:
        """Traduce una frase sin terminar, respetando las palabras ya dichas."""
        if source == target:
            return spoken + text.split()[len(spoken):]
        *bridges, last = self._translators(engine, source, target)
        try:
            for model in bridges:
                text = " ".join(model.translate([text]))
            return last.continue_from(text, " ".join(spoken)).split()
        except Exception as exc:
            raise WorkerError(f"Error traduciendo: {exc}") from exc

    # -- texto a voz ----------------------------------------------------------

    def _piper(self, language: str) -> Any:
        name = catalog.LANGUAGE_INFO[catalog.language_code(language)].voice

        def build() -> Any:
            from piper_tts import PiperVoice

            return PiperVoice.load(str(self.models_dir / f"{name}.onnx"))

        return self._cached(f"piper/{name}", build)

    def _neutts(self) -> Any:
        def build() -> Any:
            from neutts import NeuTTSMini

            # Semilla fija: la voz suena igual en todos los turnos.
            return NeuTTSMini(str(self.models_dir / "neutts"), seed=7, telemetry=False)

        return self._cached("neutts", build)

    def _speaker(self, model: Any, language: str, voice: str, clone: dict[str, str] | None) -> str | None:
        if clone:
            path = Path(clone["path"])
            stat = path.stat()
            key = (str(path), stat.st_mtime_ns, stat.st_size, clone["transcript"], clone["language"])
            if self._cloned != key:
                if self._cloned is not None:
                    model.remove_voice("user")
                    self._cloned = None
                model.add_voice("user", str(path), clone["transcript"], language=clone["language"])
                self._cloned = key
            return "user"
        # Una voz grabada en otro idioma tendría acento: se usa la propia del idioma.
        return voice if catalog.NEUTTS_VOICES.get(voice) == language else None

    def _speech(self, text: str, language: str, engine: str, voice: str,
                clone: dict[str, str] | None, speed: float) -> Iterator[tuple[bytes, int]]:
        import numpy as np

        if engine == "neutts":
            model = self._neutts()
            speaker = self._speaker(model, language, voice, clone)
            for sentence in split_sentences(text, NEUTTS_LIMIT):
                for samples in model.infer_stream(sentence, speaker=speaker, language=language):
                    yield (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes(), model.sample_rate
            return
        from piper_tts import SynthesisConfig

        piper = self._piper(language)
        settings = SynthesisConfig(length_scale=piper.config.length_scale / speed)
        for chunk in piper.synthesize(text, settings):
            yield chunk.audio_int16_bytes, chunk.sample_rate

    def synthesize(self, text: str, language: str, engine: str, voice: str = "",
                   clone: dict[str, str] | None = None, on_audio=None, speed: float = 1.0) -> bytes:
        if not text.strip():
            raise WorkerError("No hay texto que pronunciar.")
        chunks: list[bytes] = []
        rate = 22050
        try:
            for pcm, rate in self._speech(text, language, engine, voice, clone, speed):
                if not pcm:
                    continue
                chunks.append(pcm)
                if on_audio is not None:
                    on_audio(pcm16_to_wav(pcm, rate))
        except WorkerError:
            raise
        except Exception as exc:
            raise WorkerError(f"Error generando la voz: {exc}") from exc
        if not chunks:
            raise WorkerError("La síntesis de voz devolvió audio vacío.")
        return pcm16_to_wav(b"".join(chunks), rate)


def _decode(request: dict[str, Any]) -> bytes:
    try:
        audio = base64.b64decode(request.get("audio_base64") or "", validate=True)
    except ValueError as exc:
        raise WorkerError("El audio recibido no está en base64 válido.") from exc
    if not audio:
        raise WorkerError("No se recibió audio.")
    return audio


def _encode(audio: bytes) -> str:
    return base64.b64encode(audio).decode("ascii")


class LocalWorker:
    """Atiende las peticiones; el servicio ya decide qué motor usa cada capa."""

    def __init__(self, models_dir: Path) -> None:
        self.models = LocalModels(models_dir)

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        command = str(request.get("cmd") or "")
        source, target = str(request.get("source") or ""), str(request.get("target") or "")
        asr, mt, tts = (str(request.get(layer) or "") for layer in ("asr", "mt", "tts"))
        started = time.monotonic()
        result: dict[str, Any] = {"ok": True}
        if command == "ping":
            return {**result, "loaded": self.models.loaded}
        if command == "warmup":
            self._warm_recognizer(request, source, asr)
            if source != target:  # en el mismo idioma no se traduce: solo se repite con otra voz
                self.models._translators(mt, source, target)
            if request.get("improve"):
                self.models.improve("Is this sentence ready to be improved?", "en")
            self.models._neutts() if tts == "neutts" else self.models._piper(target)
            return {**result, "loaded": self.models.loaded}
        if command == "follow":
            return {**result, **self._follow(request, source, target, mt, tts),
                    "latency_ms": round((time.monotonic() - started) * 1000)}
        if command not in ("transcribe", "translate", "synthesize", "converse"):
            raise WorkerError(f"Comando desconocido: {command or 'vacío'}")

        text = str(request.get("text") or "")
        if command in ("transcribe", "converse"):
            prefix = str(request.get("prefix") or "")
            heard = "" if prefix and not request.get("audio_base64") else self._recognize(
                request, source, asr, result)
            text = join_fragments(prefix, heard, source)
            if request.get("partial"):
                if request.get("improve"):
                    text, result["carry"] = polish.ready_part(text, split_sentences(text, len(text) or 1))
                else:
                    text, result["carry"] = split_ready(text, bool(prefix), source) if text else ("", "")
                if not text:
                    return result
            result["source_text"] = text
            if not text and command == "converse":  # un ruido: no es un fallo del motor
                return {**result, "audio_base64": ""}
        if command in ("translate", "converse"):
            if source != target:
                text = self.models.translate(text, source, target, mt)
            elif request.get("improve"):
                text = " ".join(filter(None, (self.models.improve(part, source) for part in split_sentences(text))))
            result["translated_text"] = text
            if command == "converse" and not text:  # solo eran muletillas
                result["audio_base64"] = ""
                return result
        if command in ("synthesize", "converse"):
            streaming = bool(request.get("stream"))
            audio = self._speak(request, text, target, tts, streaming)
            result["audio_base64"] = "" if streaming else _encode(audio)
        result["latency_ms"] = round((time.monotonic() - started) * 1000)
        return result

    def _warm_recognizer(self, request: dict[str, Any], source: str, asr: str) -> None:
        if asr != "hex":
            self.models._recognizer(catalog.recognizer(asr, source) or asr)
            return
        try:
            self.models.warm_hex(source, str(request.get("hex_model") or ""), bool(request.get("keep")))
        except hex.HexError as exc:
            fallback = str(request.get("asr_fallback") or "")
            if not fallback:
                raise WorkerError(f"No se pudo usar Hex: {exc}") from exc
            self.models._recognizer(catalog.recognizer(fallback, source) or fallback)

    def _recognize(self, request: dict[str, Any], source: str, asr: str, result: dict[str, Any]) -> str:
        """Texto del audio. Si Hex falla se usa el otro motor y se anota en ``result``."""
        audio = _decode(request)
        if asr == "hex":
            try:
                return self.models.transcribe_hex(audio, source, str(request.get("hex_model") or ""))
            except hex.HexError as exc:
                asr = str(request.get("asr_fallback") or "")
                if not asr:
                    raise WorkerError(f"No se pudo usar Hex: {exc}") from exc
                result.update(asr=asr, asr_problem=str(exc))
        else:
            self.models.hex.close()  # ya no se usa: libera su memoria
        return self.models.transcribe(audio, source, asr, str(request.get("vocabulary") or ""))

    def _speak(self, request: dict[str, Any], text: str, target: str, tts: str, streaming: bool) -> bytes:
        return self.models.synthesize(
            text, target, tts, str(request.get("voice") or ""), request.get("clone"),
            speed=float(request.get("speed") or 1),
            on_audio=(lambda chunk: _write_response(
                {"ok": True, "event": "audio", "audio_base64": _encode(chunk)})) if streaming else None)

    def _follow(self, request: dict[str, Any], source: str, target: str, mt: str, tts: str) -> dict[str, Any]:
        """Un paso de la traducción simultánea; el estado viaja en cada petición."""
        words, times, seconds = self.models.listen(_decode(request))
        improve = bool(request.get("improve"))
        step = simultaneous.advance(
            words, times, seconds, request.get("state"), final=bool(request.get("final")),
            min_words=int(request.get("min_words") or 1), whole=improve,
            translate=lambda text, spoken: self.models.improve(text, source).split() if improve
            else self.models.translate_open(text, spoken, source, target, mt))
        if simultaneous.bare(step["say"]):
            self._speak(request, step["say"], target, tts, True)
        return step


def _write_response(payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    _PROTOCOL_OUT.write(raw)
    _PROTOCOL_OUT.flush()


def serve(worker: Any) -> int:
    """Atiende peticiones JSON por stdin hasta que se cierre o llegue ``quit``."""
    global _PROTOCOL_OUT
    _PROTOCOL_OUT = sys.stdout.buffer
    sys.stdout = sys.stderr
    if hasattr(os, "nice"):
        os.nice(5)  # la reproducción de audio va antes que los modelos
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        try:
            request = json.loads(line.decode("utf-8"))
            if not isinstance(request, dict):
                raise WorkerError("se esperaba un objeto JSON")
            if request.get("cmd") == "quit":
                _write_response({"ok": True})
                return 0
            response = worker.handle(request)
        except Exception as exc:  # el proceso debe seguir atendiendo peticiones
            response = {"ok": False, "error": str(exc) or exc.__class__.__name__}
        _write_response(response)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Motores locales de Seamless Driver")
    parser.add_argument("--models", help="directorio de modelos")
    args = parser.parse_args(argv)
    return serve(LocalWorker(Path(args.models).expanduser() if args.models else catalog.models_dir()))


if __name__ == "__main__":
    raise SystemExit(main())
