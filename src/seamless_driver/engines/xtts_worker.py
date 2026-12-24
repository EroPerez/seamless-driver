#!/usr/bin/env python3
"""Síntesis XTTS v2 persistente con referencia cacheada y audio progresivo."""
import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

import argparse
import base64
import json
import os
import sys
from pathlib import Path

from seamless_driver.engines.local_worker import pcm16_to_wav
from seamless_driver.engines.xtts import validate_reference


class Voice:
    def __init__(self, directory):
        self.directory = directory
        self.model = None
        self.profile_key = None
        self.conditioning = None

    def load(self):
        if self.model is not None:
            return
        import torch
        import torchaudio
        import soundfile
        import TTS.tts.models.xtts as xtts_module
        from TTS.tts.configs.xtts_config import XttsConfig
        from TTS.tts.models.xtts import Xtts

        def load_audio(path, sampling_rate):
            # Evita torchcodec/FFmpeg: libsndfile lee el WAV de referencia.
            data, rate = soundfile.read(str(path), dtype="float32", always_2d=True)
            audio = torch.from_numpy(data.mean(axis=1)).unsqueeze(0)
            if rate != sampling_rate:
                audio = torchaudio.functional.resample(audio, rate, sampling_rate)
            return audio.clamp(-1, 1)

        xtts_module.load_audio = load_audio
        torch.set_num_threads(min(8, os.cpu_count() or 4))
        config = XttsConfig()
        config.load_json(str(self.directory / "config.json"))
        model = Xtts(config)
        model.load_checkpoint(config, checkpoint_dir=str(self.directory), eval=True)
        model.to("cuda" if torch.cuda.is_available() else "cpu")
        self.model = model

    def synthesize(self, request, emit):
        import numpy as np
        import torch
        language = {"spa": "es", "eng": "en", "es": "es", "en": "en"}.get(request.get("language"))
        if language is None:
            raise ValueError("La voz personalizada admite inglés y español.")
        text = str(request.get("text") or "").strip()
        if not text:
            raise ValueError("El texto está vacío.")
        reference = validate_reference(request.get("reference") or "")
        self.load()
        stat = reference.stat()
        key = (str(reference), stat.st_mtime_ns, stat.st_size)
        if self.profile_key != key:
            self.conditioning = self.model.get_conditioning_latents(audio_path=[str(reference)])
            self.profile_key = key
        chunks = []
        with torch.inference_mode():
            for samples in self.model.inference_stream(
                text, language, *self.conditioning,
                stream_chunk_size=20, enable_text_splitting=True,
            ):
                pcm = (np.clip(samples.detach().cpu().numpy().reshape(-1), -1, 1)
                       * 32767).astype("<i2").tobytes()
                if not pcm:
                    continue
                chunks.append(pcm)
                if request.get("stream"):
                    emit({"ok": True, "event": "audio",
                          "audio_base64": base64.b64encode(pcm16_to_wav(pcm, 24000)).decode("ascii")})
        if not chunks:
            raise ValueError("XTTS no generó audio.")
        return {"ok": True, "voice_engine": "xtts",
                "audio_base64": "" if request.get("stream") else
                base64.b64encode(pcm16_to_wav(b"".join(chunks), 24000)).decode("ascii")}


def main():
    protocol = sys.stdout.buffer
    sys.stdout = sys.stderr
    def emit(payload):
        protocol.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
        protocol.flush()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", required=True, type=Path)
    voice = Voice(parser.parse_args().models)
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line)
            if request.get("cmd") == "quit":
                emit({"ok": True})
                return
            if request.get("cmd") != "synthesize":
                raise ValueError("Comando XTTS desconocido.")
            response = voice.synthesize(request, emit)
        except Exception as exc:
            response = {"ok": False, "error": str(exc)}
        emit(response)


if __name__ == "__main__":
    main()
