#!/usr/bin/env python3
"""Motor de traducción rápida local para Seamless Driver.

Este proceso se ejecuta con el Python del entorno privado de la app
(``venv/``) y carga una sola vez:

* faster-whisper (``whisper-base`` en int8) para ASR.
* Opus-MT es↔en convertido a CTranslate2 int8 para traducción de texto.
* Piper (``es_ES-sharvard-medium`` y ``en_US-lessac-medium``) para TTS.

Habla por stdin/stdout con líneas JSON para que el daemon (que usa el Python
del sistema con GTK) no necesite cargar estas dependencias.
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

from seamless_driver.paths import ROOT
import argparse
import base64
import io
import json
import os
import sys
import time
import wave
from pathlib import Path
from typing import Any

# A partir de aquí las librerías pueden escribir avisos en stdout; reservamos
# el stdout original solo para el protocolo JSON.
_PROTOCOL_OUT = None

SUPPORTED_LANGUAGES = {"es": "es", "spa": "es", "en": "en", "eng": "en"}
VOICE_FILES = {
    "es": "es_ES-sharvard-medium",
    "en": "en_US-lessac-medium",
}
PAIR_DIRS = {("es", "en"): "es-en", ("en", "es"): "en-es"}


class WorkerError(RuntimeError):
    """Error explicable para devolver al proceso principal."""


def _short_lang(code: str) -> str:
    value = str(code or "").strip().lower()
    if value not in SUPPORTED_LANGUAGES:
        raise WorkerError(
            "El motor rápido local solo admite español (spa/es) e inglés (eng/en)."
        )
    return SUPPORTED_LANGUAGES[value]


def default_models_dir() -> Path:
    override = os.environ.get("SEAMLESS_DRIVER_MODELS")
    if override:
        return Path(override).expanduser()
    local = ROOT / "models"
    if local.is_dir():
        return local
    xdg = Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser()
    return xdg / "seamless-driver" / "models"


def wav_to_float32(audio: bytes) -> Any:
    """Convierte un WAV PCM16 a numpy float32 mono a 16 kHz."""
    import numpy as np

    try:
        with wave.open(io.BytesIO(audio), "rb") as reader:
            channels = reader.getnchannels()
            width = reader.getsampwidth()
            rate = reader.getframerate()
            comptype = reader.getcomptype()
            frames = reader.readframes(reader.getnframes())
    except (wave.Error, EOFError) as exc:
        raise WorkerError(f"El audio recibido no es un WAV válido: {exc}") from exc
    if comptype != "NONE" or width != 2:
        raise WorkerError("El audio debe ser PCM de 16 bits.")
    if not frames or rate <= 0 or channels <= 0:
        raise WorkerError("El audio recibido está vacío.")
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        usable = (len(samples) // channels) * channels
        samples = samples[:usable].reshape(-1, channels).mean(axis=1)
    if rate != 16000 and len(samples) > 1:
        count = max(1, int(round(len(samples) * 16000 / rate)))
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


class LocalModels:
    """Carga perezosa de los modelos dentro del entorno local."""

    def __init__(self, models_dir: Path) -> None:
        self.models_dir = models_dir
        self._whisper: Any = None
        self._translators: dict[str, tuple[Any, Any, Any]] = {}
        self._voices: dict[str, Any] = {}
        self._loaded = False

    @property
    def loaded(self) -> bool:
        return self._loaded

    def load(self) -> None:
        if self._loaded:
            return
        missing: list[str] = []
        for relative in (
            "whisper-base/config.json",
            "whisper-base/model.bin",
            "whisper-base/tokenizer.json",
            "whisper-base/vocabulary.txt",
            "es-en/ct2/model.bin",
            "es-en/source.spm",
            "es-en/target.spm",
            "en-es/ct2/model.bin",
            "en-es/source.spm",
            "en-es/target.spm",
            "es_ES-sharvard-medium.onnx",
            "es_ES-sharvard-medium.onnx.json",
            "en_US-lessac-medium.onnx",
            "en_US-lessac-medium.onnx.json",
        ):
            if not (self.models_dir / relative).is_file():
                missing.append(relative)
        if missing:
            raise WorkerError(
                "Faltan modelos rápidos locales en "
                f"{self.models_dir}: {', '.join(missing[:4])}"
                + ("…" if len(missing) > 4 else "")
            )

        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise WorkerError(
                "faltan las dependencias del motor rápido local (faster-whisper)."
            ) from exc
        try:
            import ctranslate2
            import sentencepiece as spm
        except ImportError as exc:
            raise WorkerError(
                "faltan las dependencias del motor rápido local (ctranslate2/sentencepiece)."
            ) from exc
        try:
            try:
                from piper_tts import PiperVoice
            except ImportError:  # compatibilidad con versiones anteriores
                from piper import PiperVoice
        except ImportError as exc:
            raise WorkerError(
                "faltan las dependencias del motor rápido local (piper-tts)."
            ) from exc

        try:
            cpu_count = os.cpu_count() or 4
            self._whisper = WhisperModel(
                str(self.models_dir / "whisper-base"),
                device="cpu",
                compute_type="int8",
                local_files_only=True,
                cpu_threads=max(1, min(8, cpu_count)),
            )
            for pair, folder in PAIR_DIRS.items():
                base = self.models_dir / folder
                translator = ctranslate2.Translator(
                    str(base / "ct2"),
                    device="cpu",
                    compute_type="int8",
                    intra_threads=max(1, min(4, cpu_count)),
                )
                source_spm = spm.SentencePieceProcessor(
                    model_file=str(base / "source.spm")
                )
                target_spm = spm.SentencePieceProcessor(
                    model_file=str(base / "target.spm")
                )
                self._translators[pair[1]] = (translator, source_spm, target_spm)
            for lang, name in VOICE_FILES.items():
                voice_path = self.models_dir / f"{name}.onnx"
                self._voices[lang] = PiperVoice.load(
                    str(voice_path),
                    config_path=str(voice_path) + ".json",
                )
        except Exception as exc:
            self._whisper = None
            self._translators.clear()
            self._voices.clear()
            raise WorkerError(f"No se pudieron cargar los modelos locales: {exc}") from exc
        self._loaded = True

    def transcribe(self, audio: bytes, language: str) -> str:
        self.load()
        samples = wav_to_float32(audio)
        try:
            segments, _info = self._whisper.transcribe(
                samples,
                language=language,
                beam_size=1,
                condition_on_previous_text=False,
                temperature=0.0,
                vad_filter=False,
                without_timestamps=True,
            )
            text = " ".join(segment.text.strip() for segment in segments).strip()
        except Exception as exc:
            raise WorkerError(f"Error en el reconocimiento de voz local: {exc}") from exc
        return " ".join(text.split())

    def translate(self, text: str, source: str, target: str) -> str:
        self.load()
        model = self._translators.get(target)
        if model is None:
            raise WorkerError(
                "El motor rápido local solo cubre español ↔ inglés."
            )
        translator, source_spm, target_spm = model
        try:
            tokens = source_spm.encode(text, out_type=str)
            if not tokens:
                raise WorkerError("El texto reconocido está vacío.")
            output = translator.translate_batch(
                [tokens],
                beam_size=2,
                max_decoding_length=512,
            )
            translated = target_spm.decode(output[0].hypotheses[0]).strip()
        except WorkerError:
            raise
        except Exception as exc:
            raise WorkerError(f"Error traduciendo en local: {exc}") from exc
        if not translated:
            raise WorkerError("La traducción local devolvió un texto vacío.")
        return translated

    def synthesize(self, text: str, language: str, on_audio=None) -> bytes:
        self.load()
        voice = self._voices.get(language)
        if voice is None:
            raise WorkerError("No hay una voz Piper instalada para ese idioma.")
        try:
            chunks: list[bytes] = []
            rate = int(getattr(voice.config, "sample_rate", 22050))
            for chunk in voice.synthesize(text):
                chunks.append(chunk.audio_int16_bytes)
                rate = int(getattr(chunk, "sample_rate", rate) or rate)
                if on_audio is not None:
                    on_audio(pcm16_to_wav(chunk.audio_int16_bytes, rate))
            pcm = b"".join(chunks)
        except Exception as exc:
            raise WorkerError(f"Error sintetizando voz local: {exc}") from exc
        if not pcm:
            raise WorkerError("La síntesis de voz local devolvió audio vacío.")
        return pcm16_to_wav(pcm, rate)

    def converse(
        self,
        audio: bytes,
        *,
        source_lang: str,
        target_lang: str,
        on_audio=None,
    ) -> dict[str, Any]:
        source = _short_lang(source_lang)
        target = _short_lang(target_lang)
        if source == target or (source, target) not in PAIR_DIRS:
            raise WorkerError(
                "El motor rápido local solo cubre traducción entre español e inglés."
            )
        started = time.monotonic()
        source_text = self.transcribe(audio, source)
        if not source_text:
            raise WorkerError("El reconocimiento de voz local no devolvió texto.")
        translated_text = self.translate(source_text, source, target)
        audio_out = self.synthesize(translated_text, target, on_audio=on_audio)
        return {
            "ok": True,
            "audio_base64": base64.b64encode(audio_out).decode("ascii") if on_audio is None else "",
            "audio_mime": "audio/wav",
            "source_text": source_text,
            "translated_text": translated_text,
            "pipeline": "local",
            "latency_ms": round((time.monotonic() - started) * 1000),
        }


class LocalWorker:
    def __init__(self, models_dir: Path) -> None:
        self.models = LocalModels(models_dir)
        self.models_dir = models_dir

    def _status(self) -> dict[str, Any]:
        return {
            "ok": True,
            "ready": True,
            "loaded": self.models.loaded,
            "models_dir": str(self.models_dir),
            "languages": ["es", "en"],
            "pairs": ["spa->eng", "eng->spa"],
        }

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        command = str(request.get("cmd") or "").strip().lower()
        if command == "ping":
            return self._status()
        if command == "warmup":
            self.models.load()
            return self._status()
        if command == "synthesize":
            audio = self.models.synthesize(
                str(request.get("text") or ""), _short_lang(request.get("target_lang"))
            )
            return {"ok": True, "audio_base64": base64.b64encode(audio).decode("ascii")}
        if command == "translate":
            source = _short_lang(request.get("source_lang"))
            target = _short_lang(request.get("target_lang"))
            if (source, target) not in PAIR_DIRS:
                raise WorkerError("Solo se admite español ↔ inglés en local.")
            audio = base64.b64decode(request.get("audio_base64") or "", validate=True)
            source_text = self.models.transcribe(audio, source)
            if not source_text:
                raise WorkerError("No se reconoció texto.")
            return {"ok": True, "source_text": source_text,
                    "translated_text": self.models.translate(source_text, source, target)}
        if command == "converse":
            encoded = request.get("audio_base64")
            if not isinstance(encoded, str) or not encoded:
                raise WorkerError("No se recibió audio para traducir.")
            try:
                audio = base64.b64decode(encoded, validate=True)
            except Exception as exc:
                raise WorkerError("El audio recibido no está en base64 válido.") from exc
            result = self.models.converse(
                audio,
                source_lang=str(request.get("source_lang") or ""),
                target_lang=str(request.get("target_lang") or ""),
                on_audio=(
                    lambda audio: _write_response({
                        "ok": True, "event": "audio",
                        "audio_base64": base64.b64encode(audio).decode("ascii"),
                    })
                ) if request.get("stream") else None,
            )
            result["models_dir"] = str(self.models_dir)
            return result
        raise WorkerError(f"Comando local desconocido: {command or 'vacío'}")


def _write_response(payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    _PROTOCOL_OUT.write(raw)
    _PROTOCOL_OUT.flush()


def main(argv: list[str] | None = None) -> int:
    global _PROTOCOL_OUT
    _PROTOCOL_OUT = sys.stdout.buffer
    sys.stdout = sys.stderr
    parser = argparse.ArgumentParser(description="Motor rápido local de Seamless Driver")
    parser.add_argument("--models", help="directorio de modelos locales")
    args = parser.parse_args(argv)
    worker = LocalWorker(
        Path(args.models).expanduser() if args.models else default_models_dir()
    )
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        try:
            request = json.loads(line.decode("utf-8"))
            if not isinstance(request, dict):
                raise WorkerError("se esperaba un objeto JSON")
            if str(request.get("cmd") or "").strip().lower() == "quit":
                _write_response({"ok": True})
                return 0
            response = worker.handle(request)
        except WorkerError as exc:
            response = {"ok": False, "error": str(exc)}
        except Exception as exc:  # red de seguridad del protocolo
            response = {"ok": False, "error": str(exc) or exc.__class__.__name__}
        _write_response(response)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
