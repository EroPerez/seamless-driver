"""Mide una combinación de ajustes con el puente real, sin tocar los dispositivos de audio.

Una grabación entra a velocidad normal por donde entraría el micrófono o la
llamada, y la voz traducida va a un proceso que la descarta. El resto (detección
de voz, colas y motores) es lo mismo que funciona en una llamada.
"""

from __future__ import annotations

import io
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import wave
from array import array
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path
from typing import Any, Callable

from seamless_driver.audio import capture
from seamless_driver.audio.bridge import (
    CHANNELS, FRAME_BYTES, FRAME_MS, SAMPLE_RATE, AudioBridge, pcm16_rms, pcm16_to_wav)
from seamless_driver.engines import catalog
from seamless_driver.engines.local import LocalPipeline
from seamless_driver.engines.simultaneous import bare

# Varias frases y sin cifras, que cada motor escribe a su manera.
PHRASES = {
    "spa": "Buenos días a todos. Hoy quiero contaros cómo va el proyecto nuevo, porque hemos avanzado mucho "
           "esta semana. El viernes tendremos lista la primera versión, y me gustaría que la probarais antes "
           "de la reunión con el cliente.",
    "eng": "Good morning, everyone. Today I want to tell you how the new project is going, because we have made "
           "a lot of progress this week. The first version will be ready on Friday, and I would like you to try it "
           "before the meeting with the client.",
}
RUN_TIMEOUT = 180.0  # sin contar lo que dura la grabación
GAP_S = 0.05  # un corte más corto no se nota

# Entrega el WAV en tiempo real y después silencio; anota cuándo empezó.
_FEED = """import sys, time, wave
wav = wave.open(sys.argv[1]); size = int(sys.argv[3]); out = sys.stdout.buffer
start = time.time(); open(sys.argv[2], "w").write(repr(start)); sent = 0
while True:
    data = wav.readframes(size // 2)
    out.write(data + bytes(size - len(data))); out.flush(); sent += 1
    time.sleep(max(0, start + sent * float(sys.argv[4]) - time.time()))
"""
_DISCARD = "import sys\nwhile sys.stdin.buffer.read(65536): pass"


class BenchError(RuntimeError):
    """No se pudo medir."""


class Cancelled(BenchError):
    """El agente canceló la medida."""


@dataclass
class Sample:
    """Una grabación (WAV mono de 16 kHz) y lo que se dice en ella."""

    wav: bytes
    text: str


def to_16k(audio: bytes) -> bytes:
    """Convierte un WAV PCM de 16 bits a mono y 16 kHz, promediando las muestras."""
    try:
        with wave.open(io.BytesIO(audio), "rb") as wav:
            rate, channels, width = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
            pcm = array("h", wav.readframes(wav.getnframes())) if width == 2 else None
    except (wave.Error, EOFError, ValueError) as exc:
        raise BenchError("La grabación no es un WAV PCM válido.") from exc
    if not pcm:
        raise BenchError("La grabación debe ser un WAV PCM de 16 bits y no estar vacía.")
    if sys.byteorder != "little":
        pcm.byteswap()
    mono = [sum(pcm[n:n + channels]) / channels for n in range(0, len(pcm), channels)] if channels > 1 else pcm
    if rate != SAMPLE_RATE:
        total, step = [0.0, *accumulate(mono)], rate / SAMPLE_RATE

        def area(position: float) -> float:
            index = min(int(position), len(mono) - 1)
            return total[index] + (position - index) * mono[index]

        # Al subir la frecuencia el tramo es menor que una muestra, y sirve igual.
        mono = [(area((n + 1) * step) - area(n * step)) / step for n in range(int(len(mono) / step))]
    out = array("h", (max(-32768, min(32767, round(value))) for value in mono))
    if sys.byteorder != "little":
        out.byteswap()
    return pcm16_to_wav(out.tobytes())


def _pcm(wav_bytes: bytes) -> bytes:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
        return wav.readframes(wav.getnframes())


def _seconds(wav_bytes: bytes) -> float:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
        return wav.getnframes() / wav.getframerate()


def frame_levels(wav_bytes: bytes) -> list[float]:
    pcm = _pcm(wav_bytes)
    return [pcm16_rms(pcm[n:n + FRAME_BYTES]) for n in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES)]


def voice_span(wav_bytes: bytes) -> tuple[float, float]:
    """Segundos en los que empieza y acaba la voz, sin depender del umbral que se mide."""
    levels = frame_levels(wav_bytes)
    limit = max(levels, default=0.0) * 0.1
    voiced = [index for index, level in enumerate(levels) if level > limit]
    if not voiced:
        raise BenchError("La grabación está en silencio.")
    return voiced[0] * FRAME_MS / 1000, (voiced[-1] + 1) * FRAME_MS / 1000


def microphone_levels(wav_bytes: bytes) -> dict[str, Any]:
    """Ruido de fondo, voz y un umbral entre los dos para empezar a probar."""
    levels = sorted(frame_levels(wav_bytes))
    if not levels:
        raise BenchError("La grabación está vacía.")
    noise = levels[len(levels) // 10]
    speech = levels[int(len(levels) * 0.8)]
    clear = speech >= 0.005 and speech >= 4 * noise
    return {
        "noise_rms": round(noise, 4), "speech_rms": round(speech, 4), "clear_speech": clear,
        # La media geométrica queda a la misma distancia, en decibelios, de la voz y del ruido.
        "suggested_vad_threshold": round(min(0.5, max(0.005, math.sqrt(noise * speech))), 4) if clear else None,
    }


def recognition_error(expected: str, heard: str, language: str) -> float:
    """Porcentaje de palabras mal reconocidas; de caracteres, en idiomas sin espacios."""
    def units(text: str) -> list[str]:
        words = [word for word in map(bare, unicodedata.normalize("NFC", text).split()) if word]
        return list("".join(words)) if language in ("cmn", "jpn") else words

    want, got = units(expected), units(heard)
    if not want:
        raise BenchError("Falta el texto de la grabación.")
    row = list(range(len(got) + 1))
    for i, word in enumerate(want, 1):
        previous, row[0] = row[0], i
        for j, other in enumerate(got, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (word != other))
    return round(100 * row[-1] / len(want), 1)


def record(source: str, seconds: int, cancel: threading.Event) -> bytes:
    """Graba el micrófono con la misma orden que usa el puente."""
    size = seconds * 1000 // FRAME_MS * FRAME_BYTES
    try:
        proc = subprocess.Popen(capture.capture_command(source, "a", SAMPLE_RATE, CHANNELS),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError as exc:
        raise BenchError(f"No se pudo abrir el micrófono: {exc}") from exc
    # Una fuente que no entrega nada dejaría la lectura esperando para siempre.
    done = threading.Event()

    def watch() -> None:
        deadline = time.monotonic() + seconds + 5
        while not done.wait(0.1):
            if cancel.is_set() or time.monotonic() > deadline:
                proc.terminate()
                return

    threading.Thread(target=watch, daemon=True).start()
    try:
        pcm = proc.stdout.read(size)
    finally:
        done.set()
        proc.kill()
        proc.wait()
        proc.stdout.close()
    if cancel.is_set():
        raise Cancelled("Grabación cancelada.")
    if len(pcm) < size:
        raise BenchError("El micrófono no entregó audio. Revisa el dispositivo elegido en Ajustes.")
    return pcm16_to_wav(pcm)


class _Settings:
    """Ajustes que se miden; no se guardan."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self._cfg = cfg

    def get(self) -> dict[str, Any]:
        return dict(self._cfg)


class _NoDevices:
    def ensure_virtual_devices(self) -> dict[str, Any]:
        return {"ready": True}

    def mic_playback_device(self) -> str:
        return "medida"

    def call_capture_source(self) -> str:
        return "medida"


class _FileIO:
    """Sustituye al micrófono y a los altavoces por archivos."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def required_binaries(self) -> tuple[str, ...]:
        return ()

    def capture_command(self, _source: str, side: str, _rate: int, _channels: int) -> list[str]:
        return [sys.executable, "-c", _FEED, str(self.folder / f"{side}.wav"), str(self.folder / f"{side}.start"),
                str(FRAME_BYTES), str(FRAME_MS / 1000)]

    def playback_command(self, _device: str, _rate: int, _channels: int) -> list[str]:
        return [sys.executable, "-c", _DISCARD]

    def file_command(self, _path: str, _device: str) -> list[str]:
        return [sys.executable, "-c", ""]


class _Probe:
    """Motores reales, anotando cuándo sale cada trozo de voz."""

    def __init__(self, pipeline: LocalPipeline, cfg: dict[str, Any]) -> None:
        self._pipeline = pipeline
        self.voice: dict[str, list[tuple[float, float]]] = {"a": [], "b": []}

    def check(self, cfg: dict[str, Any]) -> None:
        self._pipeline.check(cfg)

    def warmup(self, _cfg: dict[str, Any]) -> None:
        """Ya se cargó antes de empezar a medir."""

    def _heard(self, side: str, on_audio: Callable[[bytes], None] | None):
        if on_audio is None:
            return None

        def note(chunk: bytes) -> None:
            self.voice[side].append((time.time(), _seconds(chunk)))
            on_audio(chunk)
        return note

    def converse(self, audio: bytes, *, clone: bool, on_audio=None, **options: Any):
        side = "a" if clone else "b"  # el puente solo imita la voz del lado A
        turn = self._pipeline.converse(audio, clone=clone, on_audio=self._heard(side, on_audio), **options)
        if turn.audio:
            self.voice[side].append((time.time(), _seconds(turn.audio)))
        return turn

    def follow(self, audio: bytes, *, clone: bool, on_audio, **options: Any):
        return self._pipeline.follow(audio, clone=clone, on_audio=self._heard("a" if clone else "b", on_audio),
                                     **options)


def _usage(pid: int | None) -> tuple[float, float] | None:
    """Segundos de procesador y MB de memoria de un proceso. Solo en Linux."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        cpu = (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
        return cpu, int(fields[21]) * os.sysconf("SC_PAGE_SIZE") / 1e6
    except (OSError, ValueError, IndexError, AttributeError):
        return None


def _timing(voice: list[tuple[float, float]], began: float, ended: float) -> dict[str, Any]:
    """Retardo y cortes de la voz traducida, tal como sonaría seguida."""
    if not voice:
        return {"first_voice_s": None, "end_lag_s": None, "gaps_s": None, "longest_gap_s": None}
    until, gaps = voice[0][0], []
    for at, seconds in voice:
        if at - until > GAP_S:
            gaps.append(at - until)
        until = max(at, until) + seconds
    return {"first_voice_s": round(voice[0][0] - began, 2), "end_lag_s": round(until - ended, 2),
            "gaps_s": round(sum(gaps), 2), "longest_gap_s": round(max(gaps, default=0.0), 2)}


def measure(pipeline: LocalPipeline, cfg: dict[str, Any], samples: dict[str, Sample], *,
            cancel: threading.Event, progress: Callable[[str], None] = lambda _message: None) -> dict[str, Any]:
    """Pasa las grabaciones por el puente y mide lo que oiría la otra persona."""
    progress("Cargando los motores")
    pipeline.warmup(cfg)
    if cancel.is_set():
        raise Cancelled("Medida cancelada.")
    spans = {side: voice_span(sample.wav) for side, sample in samples.items()}
    length = max(_seconds(sample.wav) for sample in samples.values())
    # Tras la grabación hace falta el silencio que cierra la última frase.
    tail = max(cfg["silence_ms"], cfg["stream_silence_ms"]) / 1000 + 1
    probe = _Probe(pipeline, cfg)
    with tempfile.TemporaryDirectory(prefix="seamless-medida-") as tmp:
        folder = Path(tmp)
        for side in ("a", "b"):
            wav = samples[side].wav if side in samples else pcm16_to_wav(bytes(FRAME_BYTES))
            (folder / f"{side}.wav").write_bytes(wav)
        bridge = AudioBridge(_Settings(cfg), audio=_NoDevices(), pipeline=lambda: probe, io=_FileIO(folder))
        before = _usage(pipeline.pid)
        bridge.start()
        started = time.monotonic()
        idle = 0
        try:
            while idle < 3:
                if cancel.wait(0.1):
                    raise Cancelled("Medida cancelada.")
                elapsed = time.monotonic() - started
                if elapsed > length + tail + RUN_TIMEOUT:
                    raise BenchError("Los motores no siguen el ritmo: la medida no terminó a tiempo.")
                progress(f"Midiendo: {min(elapsed, length):.0f} de {length:.0f} s de voz")
                state = bridge.snapshot()
                busy = state["queued"] or bridge.live_pending() or elapsed < length + tail
                idle = 0 if busy else idle + 1
            after = _usage(pipeline.pid)
        finally:
            bridge.stop()
        starts = {side: float((folder / f"{side}.start").read_text()) for side in samples}
    sides = {}
    for side, sample in samples.items():
        turns = [turn for turn in state["turns"] if turn["side"] == side]
        heard = " ".join(turn["source_text"] for turn in turns if turn["source_text"])
        language = cfg["language_a"] if side == "a" else cfg["language_b"]
        begin, end = (starts[side] + point for point in spans[side])
        sides[side] = {
            **_timing(probe.voice[side], begin, end),
            "recognition_error_pct": recognition_error(sample.text, heard, language),
            "turns": len(turns),
            "engines": sorted({turn["pipeline"] for turn in turns if turn["pipeline"]}),
            "warnings": sorted({warning for turn in turns for warning in turn["warnings"]}),
            "errors": sorted({turn["error"] for turn in turns if turn["error"]}),
            "heard": heard,
            "translated": " ".join(turn["translated_text"] for turn in turns if turn["translated_text"]),
        }
    result: dict[str, Any] = {"sides": sides, "speech_s": round(sum(end - begin for begin, end in spans.values()), 1)}
    if before and after:
        # 100 % es todo el procesador ocupado mientras dura la grabación.
        result["cpu_pct"] = round(100 * (after[0] - before[0]) / length / (os.cpu_count() or 1))
        result["memory_mb"] = round(after[1])
    return result


def builtin_sample(pipeline: LocalPipeline, cfg: dict[str, Any], language: str) -> Sample:
    """Una frase conocida, leída por el motor de voz instalado para ese idioma."""
    plain = {**cfg, "voice_a": "", "voice_b": "", "tts_engine": "piper"}
    text = PHRASES.get(language) or pipeline.translate(
        PHRASES["eng"], source_lang="eng", target_lang=language, cfg=plain)[0]
    audio = to_16k(pipeline.synthesize(text, language=catalog.language_code(language), cfg=plain)[0])
    lead = bytes(FRAME_BYTES * 25)  # medio segundo de silencio, como en una llamada
    return Sample(pcm16_to_wav(lead + _pcm(audio)), text)
