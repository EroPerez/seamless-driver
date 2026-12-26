#!/usr/bin/env python3
"""Proceso que imita una voz con OpenVoice V2 y MeloTTS, siempre en CPU.

Corre con el Python de ``venv-openvoice/`` y habla por stdin/stdout con líneas
JSON, igual que ``local_worker.py``. MeloTTS lee el texto con su voz base y
OpenVoice cambia el timbre por el de la grabación. No se conecta a Internet.

``VoiceClonerService`` también se puede usar directamente::

    service = VoiceClonerService(OpenVoicePaths(models, models / "checkpoints_v2"), voices)
    voice = service.add_voice("mi-voz.wav")
    print(service.synthesize("Hola a todos", voice, "ES"))
"""

from __future__ import annotations

import os
import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

import argparse
import hashlib
import re
import tempfile
import threading
import warnings
from pathlib import Path
from typing import Any

from seamless_driver.engines import openvoice
from seamless_driver.engines.local_worker import THREADS, WorkerError, _encode, serve
from seamless_driver.engines.openvoice import LANGUAGES, OpenVoicePaths

DEVICE = "cpu"


class VoiceClonerService:
    """Carga cada modelo una sola vez y recuerda el timbre de cada voz."""

    def __init__(self, paths: OpenVoicePaths, voices: Path, output: Path | None = None) -> None:
        self.paths = OpenVoicePaths(paths.models.resolve(), paths.checkpoints.resolve())
        self.voices = voices.resolve()
        self.output = output
        self._lock = threading.RLock()
        self._converter: Any = None
        self._speakers: dict[str, tuple[Any, int, Any]] = {}  # idioma: MeloTTS, voz base y su timbre
        self._targets: dict[str, Any] = {}  # voz: target_se

    # -- modelos --------------------------------------------------------------

    def _prepare(self) -> None:
        """Las librerías buscan sus datos en Internet: se les indica dónde están ya."""
        os.environ.update(
            HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1",
            TOKENIZERS_PARALLELISM="false", CUDA_VISIBLE_DEVICES="",
            TORCH_HOME=str(self.paths.models / "torch"), NLTK_DATA=str(self.paths.models / "nltk"))
        # MeloTTS pide los BERT por su nombre («bert-base-uncased»); una carpeta
        # con ese nombre en el directorio actual tiene prioridad sobre la descarga.
        os.chdir(self.paths.models / "bert")

    def _tone_converter(self) -> Any:
        if self._converter is None:
            self._prepare()
            import torch
            from openvoice.api import OpenVoiceBaseClass, ToneColorConverter

            class Converter(ToneColorConverter):
                # El constructor original falla con enable_watermark=False, y sin
                # él descarga de Internet el modelo de la marca de agua.
                def __init__(self, config: Path) -> None:
                    OpenVoiceBaseClass.__init__(self, str(config), device=DEVICE)
                    self.watermark_model = None
                    self.version = getattr(self.hps, "_version_", "v1")

            converter = Converter(self.paths.converter_config)
            # load_ckpt usa map_location=self.device, es decir, la CPU.
            converter.load_ckpt(str(self.paths.converter_checkpoint))
            torch.set_num_threads(THREADS)
            self._converter = converter
        return self._converter

    def _speaker(self, code: str) -> tuple[Any, int, Any]:
        if code not in self._speakers:
            lost = self.paths.missing(code)
            if lost:
                raise WorkerError(f"Falta un archivo de OpenVoice: {lost}. Repite la instalación con --with-openvoice.")
            self._tone_converter()
            import torch
            from melo.api import TTS

            folder = self.paths.melo(code)
            model = TTS(LANGUAGES[code].melo, device=DEVICE, use_hf=False,
                        config_path=str(folder / "config.json"), ckpt_path=str(folder / "checkpoint.pth"))
            embedding = torch.load(self.paths.base_embedding(code), map_location=DEVICE, weights_only=True)
            self._speakers[code] = (model, next(iter(vars(model.hps.data.spk2id).values())), embedding)
        return self._speakers[code]

    # -- voces ----------------------------------------------------------------

    def _voice_file(self, voice_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", voice_id):
            raise WorkerError("El nombre de la voz solo admite letras, números, guiones y guiones bajos.")
        return self.voices / f"{voice_id}.pth"

    def add_voice(self, reference: str | Path) -> str:
        """Extrae el timbre de una grabación WAV o MP3 y devuelve su ``voice_id``.

        El identificador sale del contenido del archivo: la misma grabación no se
        vuelve a analizar, ni siquiera después de reiniciar.
        """
        path = Path(reference).expanduser()
        if not path.is_file():
            raise WorkerError(f"No existe la grabación de referencia: {path}")
        with path.open("rb") as handle:
            voice_id = hashlib.file_digest(handle, "sha256").hexdigest()[:32]
        with self._lock:
            stored = self._voice_file(voice_id)
            if voice_id not in self._targets and not stored.is_file():
                self._targets[voice_id] = self._extract(path, stored)
        return voice_id

    def _extract(self, path: Path, stored: Path) -> Any:
        converter = self._tone_converter()
        import librosa
        import soundfile
        import torch
        from openvoice import se_extractor

        # Sin esto haría falta el programa ffmpeg para leer el audio.
        se_extractor.get_audio_tensor = lambda file: torch.from_numpy(librosa.load(file, sr=16000)[0])
        with tempfile.TemporaryDirectory(prefix="seamless-voz-") as folder:
            clean = Path(folder) / "referencia.wav"
            try:
                samples, rate = librosa.load(path, sr=None, mono=True)
                soundfile.write(clean, samples, rate, subtype="PCM_16")
            except Exception as exc:
                raise WorkerError(f"No se puede leer la grabación de referencia: {path}") from exc
            try:
                target, _name = se_extractor.get_se(str(clean), converter, target_dir=folder, vad=True)
            except (AssertionError, NotImplementedError) as exc:
                raise WorkerError("La grabación de referencia necesita más de 5 segundos de voz.") from exc
            finally:
                torch.set_num_threads(THREADS)  # el detector de voz lo deja en uno
        self.voices.mkdir(parents=True, exist_ok=True)
        draft = stored.with_suffix(".tmp")
        try:
            torch.save(target, draft)
            os.replace(draft, stored)
        finally:
            draft.unlink(missing_ok=True)
        return target

    def _target(self, voice_id: str) -> Any:
        if voice_id not in self._targets:
            stored = self._voice_file(voice_id)
            if not stored.is_file():
                raise WorkerError(f"No existe la voz «{voice_id}». Añádela antes con su grabación.")
            import torch

            self._targets[voice_id] = torch.load(stored, map_location=DEVICE, weights_only=True)
        return self._targets[voice_id]

    # -- síntesis -------------------------------------------------------------

    def _temporary(self) -> Path:
        handle, name = tempfile.mkstemp(prefix="seamless-voz-", suffix=".wav", dir=self.output)
        os.close(handle)
        return Path(name)

    def synthesize(self, text: str, voice_id: str, language: str = "ES", speed: float = 1.0) -> str:
        """Lee ``text`` con esa voz y devuelve la ruta del WAV, que pasa a ser de quien llama."""
        if not text.strip():
            raise WorkerError("No hay texto que pronunciar.")
        if not openvoice.MIN_SPEED <= speed <= openvoice.MAX_SPEED:
            raise WorkerError(f"La velocidad debe estar entre {openvoice.MIN_SPEED} y {openvoice.MAX_SPEED}.")
        try:
            code = openvoice.language(language)
        except ValueError as exc:
            raise WorkerError(str(exc)) from exc
        with self._lock:
            target = self._target(voice_id)
            model, speaker, source = self._speaker(code)
            base, final = self._temporary(), self._temporary()
            try:
                model.tts_to_file(text, speaker, str(base), speed=speed, quiet=True)
                self._tone_converter().convert(str(base), source, target, str(final))
            except Exception as exc:
                final.unlink(missing_ok=True)
                raise WorkerError(f"Error generando la voz: {exc}") from exc
            finally:
                base.unlink(missing_ok=True)
        return str(final)

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        if request.get("cmd") != "clone":
            raise WorkerError(f"Comando desconocido: {request.get('cmd') or 'vacío'}")
        voice = self.add_voice(str(request.get("reference") or ""))
        audio = Path(self.synthesize(str(request.get("text") or ""), voice, str(request.get("language") or ""),
                                     float(request.get("speed") or 1)))
        try:
            return {"ok": True, "voice_id": voice, "audio_base64": _encode(audio.read_bytes())}
        finally:
            audio.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clonación de voz de Seamless Driver")
    parser.add_argument("--models", type=Path, required=True, help="carpeta openvoice de los modelos")
    parser.add_argument("--checkpoints", type=Path, required=True, help="carpeta checkpoints_v2")
    parser.add_argument("--voices", type=Path, required=True, help="carpeta donde se guarda el timbre de cada voz")
    args = parser.parse_args(argv)
    # Alguna librería lanza programas que escriben en la salida estándar, que se
    # reserva para el protocolo: se les deja la de errores.
    protocol = _sys.stdout = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    warnings.simplefilter("ignore")  # decenas de avisos de las librerías, en cada arranque
    with protocol:
        return serve(VoiceClonerService(OpenVoicePaths(args.models, args.checkpoints), args.voices))


if __name__ == "__main__":
    raise SystemExit(main())
