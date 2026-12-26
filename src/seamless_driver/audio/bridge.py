#!/usr/bin/env python3
"""Puente de audio bidireccional para llamadas con dos lados y VAD.

Flujo de un turno:

* Lado ``a`` (tú): se captura el micrófono físico, el VAD cierra la frase y se
  traduce con los motores locales. El audio traducido se reproduce en
  ``seamless_driver_mic_sink``, cuyo monitor alimenta el micrófono virtual
  ``Seamless-Driver-Mic`` que ve la app de llamadas.
* Lado ``b`` (llamada): se captura el monitor de ``Seamless-Driver-Call``, se
  detecta la voz remota y su traducción se reproduce en la salida física del
  usuario (auriculares/altavoz).

Cada lado tiene su hilo de traducción; el texto llega junto con el audio.
"""

from __future__ import annotations

import io
import math
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import wave
from array import array
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from seamless_driver.core.config import ConfigStore
from seamless_driver.engines import local as local_pipeline
from seamless_driver.audio import capture as audio_io
from seamless_driver.audio.devices import VirtualAudioManager, _clean_env, create_audio_manager

SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2
FRAME_MS = 20
FRAME_BYTES = SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH * FRAME_MS // 1000
MAX_EVENTS = 80
# Colas amplias: es preferible oír con retraso antes que perder lo que se dijo.
MAX_PENDING_JOBS = 32
MAX_PENDING_AUDIO = 256
# Tope de la espera por turno, para que un ruido continuo en el micrófono no
# deje muda la traducción remota.
MAX_HOLD_S = 20.0
PLAY_SLICE_S = 0.1
PLAY_LEAD_S = 0.2  # audio entregado por adelantado, para que no haya cortes
# Al trocear una frase larga se busca una pausa; sin ella, el punto más flojo.
CUT_PAUSE_MS = 120
CUT_SEARCH_MS = 1500
# Un chasquido no cuenta como hablar.
TALK_MS = 200
# Modo simultáneo: cada cuánto audio nuevo se relee la frase y cuánto se lee como mucho de una vez.
LIVE_STEP_S = 0.6
LIVE_TAKE_S = 6.0
# Palabras por grupo de voz: pocas si hace falta sonar ya, más si aún queda audio por sonar.
LIVE_WORDS = 3
LIVE_WORDS_AHEAD = 7
LIVE_AHEAD_S = 1.5
LIVE_OPEN_S = 25.0  # una frase abierta se cierra aquí aunque no se entienda
LIVE_QUEUE_S = 60.0  # audio sin leer que se guarda; si hay más, se pierde lo más antiguo
LIVE_LATE_S = 8.0  # audio sin leer con el que se avisa de que el equipo no da abasto


LIVE_LATE = "El equipo no da abasto en modo simultáneo. Prueba la traducción por fragmentos."
LIVE_FALLBACK = ("El modo simultáneo necesita Parakeet y un idioma que admita; "
                 "este lado se traduce por fragmentos.")


class AudioBridgeError(RuntimeError):
    """Error arrancando o manteniendo el puente de audio."""


def pcm16_rms(pcm: bytes) -> float:
    """RMS normalizado (0..1) de PCM signed 16-bit little-endian."""
    if not pcm:
        return 0.0
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return 0.0
    total = 0.0
    for sample in samples:
        total += sample * sample
    return math.sqrt(total / len(samples)) / 32768.0


def pcm16_to_wav(pcm: bytes, rate: int = SAMPLE_RATE) -> bytes:
    """Envuelve PCM mono s16le en un WAV en memoria."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(CHANNELS)
        wav.setsampwidth(SAMPLE_WIDTH)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


class VadSegmenter:
    """Detector de actividad de voz por frames de 20 ms.

    Mantiene un pre-roll corto para no cortar el inicio de las palabras y
    devuelve el PCM de una intervención cuando encuentra suficiente silencio
    posterior (o alcanza el máximo configurado). Con ``streaming``, una frase
    larga se trocea en una pausa y ``partial`` indica que continúa; ``b""``
    avisa de que terminó sin añadir más voz.
    """

    def __init__(
        self,
        *,
        threshold: float,
        silence_ms: int,
        min_utterance_ms: int,
        max_utterance_ms: int,
        frame_ms: int = FRAME_MS,
        pre_roll_ms: int = 160,
        streaming: bool = False,
    ) -> None:
        self.threshold = float(threshold)
        self.silence_ms = int(silence_ms)
        self.min_utterance_ms = int(min_utterance_ms)
        self.max_utterance_ms = int(max_utterance_ms)
        self.frame_ms = int(frame_ms)
        self.streaming = streaming
        pre_roll_frames = max(1, math.ceil(pre_roll_ms / max(1, frame_ms)))
        self._pre_roll: deque[bytes] = deque(maxlen=pre_roll_frames)
        self._frames: list[bytes] = []
        self._levels: list[float] = []
        self.partial = False
        self.capturing = False
        self._voiced_ms = 0
        self._silence_acc = 0
        self._total_ms = 0
        self._last_voice_index = 0
        self._continuing = False

    def reset(self) -> None:
        self._pre_roll.clear()
        self._frames = []
        self._levels = []
        self.capturing = False
        self._voiced_ms = 0
        self._silence_acc = 0
        self._total_ms = 0
        self._last_voice_index = 0
        self._continuing = False

    def _finish(self) -> bytes:
        limit = self._last_voice_index if self._last_voice_index > 0 else len(self._frames)
        pcm = b"".join(self._frames[:limit])
        self.reset()
        return pcm

    @property
    def talking(self) -> bool:
        """Voz sostenida, no un ruido suelto."""
        return self.capturing and (self._continuing or self._voiced_ms >= TALK_MS)

    def flush(self) -> bytes | None:
        """Cierra lo que hubiera a medias."""
        continuing, voiced = self._continuing, self._voiced_ms
        self.partial = False
        if self.capturing and voiced and (continuing or voiced >= self.min_utterance_ms):
            return self._finish()
        self.reset()
        return b"" if continuing else None

    def _cut(self, index: int) -> bytes:
        """Entrega los primeros ``index`` frames y sigue con el resto, sin perder nada."""
        pcm = b"".join(self._frames[:index])
        self._frames, self._levels = self._frames[index:], self._levels[index:]
        voiced = [n for n, level in enumerate(self._levels, 1) if level >= self.threshold * 0.75]
        self._pre_roll.clear()
        self._total_ms = len(self._frames) * self.frame_ms
        self._voiced_ms = len(voiced) * self.frame_ms
        self._last_voice_index = voiced[-1] if voiced else 0
        self._silence_acc = (len(self._frames) - self._last_voice_index) * self.frame_ms
        self._continuing = self.partial = True
        return pcm

    def _quietest(self) -> int:
        """Punto más flojo del final: ahí es menos probable partir una palabra."""
        first = max(3, len(self._levels) - CUT_SEARCH_MS // self.frame_ms)
        return min(range(len(self._levels), first - 1, -1), key=lambda n: sum(self._levels[n - 3:n]))

    def feed(self, pcm_frame: bytes, rms: float) -> bytes | None:
        """Consume un frame; devuelve PCM si se cierra una intervención."""
        frame = bytes(pcm_frame)
        self.partial = False
        if not self.capturing:
            self._pre_roll.append(frame)
            if rms >= self.threshold:
                self.capturing = True
                self._frames = list(self._pre_roll)
                self._levels = [0.0] * (len(self._frames) - 1) + [rms]
                self._voiced_ms = self.frame_ms
                self._silence_acc = 0
                self._total_ms = len(self._frames) * self.frame_ms
                self._last_voice_index = len(self._frames)
            return None

        self._frames.append(frame)
        self._levels.append(rms)
        self._total_ms += self.frame_ms
        if rms >= self.threshold * 0.75:
            self._voiced_ms += self.frame_ms
            self._silence_acc = 0
            self._last_voice_index = len(self._frames)
        else:
            self._silence_acc += self.frame_ms

        if self._silence_acc >= self.silence_ms:
            return self.flush()
        if self._total_ms >= self.max_utterance_ms:
            if self._voiced_ms < self.min_utterance_ms:
                return self.flush()
            if not self.streaming:
                return self._finish()
            if self._silence_acc >= CUT_PAUSE_MS:
                return self._cut(len(self._frames))
            if self._total_ms >= self.max_utterance_ms * 1.5:
                return self._cut(self._quietest())
        return None


class LiveSegmenter(VadSegmenter):
    """Entrega la voz según llega, en vez de esperar a que acabe la intervención."""

    def __init__(self, *, threshold: float, silence_ms: int, min_utterance_ms: int) -> None:
        super().__init__(threshold=threshold, silence_ms=silence_ms, min_utterance_ms=min_utterance_ms,
                         max_utterance_ms=sys.maxsize)

    def follow(self, pcm_frame: bytes, rms: float) -> tuple[bytes, bool]:
        """Voz nueva y si la intervención terminó. Un ruido corto no entrega nada."""
        ended = self.feed(pcm_frame, rms) is not None
        if not self.capturing or self._voiced_ms < self.min_utterance_ms:
            return b"", ended
        fresh = b"".join(self._frames)
        self._frames, self._levels = [], []
        return fresh, ended


class PlaybackWorker:
    """Cola de reproducción WAV para un lado, con interrupción (barge-in)."""

    def __init__(
        self,
        side: str,
        *,
        device_provider: Callable[[], str],
        on_playing: Callable[[str, bool], None],
        on_error: Callable[[str, str], None],
        work_dir: Path,
        hold: Callable[[], bool] | None = None,
        io: Any = audio_io,
    ) -> None:
        self.side = side
        self.io = io
        self.hold = hold
        self._held_since: float | None = None
        self.device_provider = device_provider
        self.on_playing = on_playing
        self.on_error = on_error
        self.work_dir = work_dir
        self._queue: queue.Queue[tuple[bytes, int] | None] = queue.Queue()
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None
        self._playing = False
        self._generation = 0

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop, name=f"seamless-play-{self.side}", daemon=True
        )
        self._thread.start()

    def enqueue(self, wav_bytes: bytes) -> None:
        if self._stop_event.is_set() or not wav_bytes:
            return
        with self._lock:
            generation = self._generation
        self._queue.put((wav_bytes, generation))

    def _set_playing(self, value: bool) -> None:
        if self._playing == value:
            return
        self._playing = value
        try:
            self.on_playing(self.side, value)
        except Exception:
            pass

    def _wait_turn(self, generation: int) -> bool:
        """Espera mientras ``hold`` lo pida. False si el audio se canceló."""
        while not self._stop_event.is_set() and generation == self._generation:
            if self.hold is None or not self.hold():
                self._held_since = None
                return True
            now = time.monotonic()
            if self._held_since is None:
                self._held_since = now
            elif now - self._held_since >= MAX_HOLD_S:
                return True
            self._set_playing(False)
            self._stop_event.wait(0.02)
        return False

    def interrupt(self) -> None:
        """Corta la reproducción actual y descarta lo que estuviera en cola."""
        with self._lock:
            self._generation += 1
            proc = self._proc
        while True:
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except queue.Empty:
                break
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=0.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._set_playing(False)

    def stop(self) -> None:
        self._stop_event.set()
        self.interrupt()
        self._queue.put(None)
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)
        self._thread = None

    def _loop(self) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        while not self._stop_event.is_set():
            try:
                item = self._queue.get(timeout=0.15)
            except queue.Empty:
                continue
            if item is None:
                self._queue.task_done()
                break
            wav_bytes, generation = item
            with self._lock:
                current = self._generation
            try:
                if generation == current:
                    self._play(wav_bytes, generation)
            finally:
                self._queue.task_done()
                if self._queue.empty():
                    self._set_playing(False)

    def _play(self, wav_bytes: bytes, generation: int) -> None:
        if not self._wait_turn(generation):
            return
        path = self.work_dir / f"play-{self.side}-{uuid.uuid4().hex}.wav"
        try:
            path.write_bytes(wav_bytes)
            device = self.device_provider() or "@DEFAULT_SINK@"
            with self._lock:
                if self._stop_event.is_set() or generation != self._generation:
                    return
                proc = subprocess.Popen(
                    self.io.file_command(str(path), device),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=_clean_env(),
                )
                self._proc = proc
            # Fuera del cerrojo: on_playing toma el del puente.
            self._set_playing(True)
            returncode = proc.wait()
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                cancelled = generation != self._generation or self._stop_event.is_set()
            if returncode != 0 and not cancelled:
                self.on_error(self.side, f"paplay terminó con código {returncode}")
        except FileNotFoundError:
            self.on_error(self.side, "no se encontró 'paplay' en el sistema")
        except OSError as exc:
            self.on_error(self.side, f"no se pudo reproducir audio: {exc}")
        finally:
            try:
                path.unlink()
            except OSError:
                pass


class StreamingPlaybackWorker(PlaybackWorker):
    """Salida PCM persistente; cada fragmento conserva su frecuencia real."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._format = None
        self._end = 0.0  # cuándo se acaba el audio ya entregado
        self._queue = queue.Queue(maxsize=MAX_PENDING_AUDIO)

    def backlog(self) -> float:
        """Segundos de audio que faltan por sonar."""
        waiting = sum((len(item[0]) - 44) / (2 * int.from_bytes(item[0][24:28], "little"))
                      for item in list(self._queue.queue) if item)
        return waiting + max(0.0, self._end - time.monotonic())

    def enqueue(self, wav_bytes: bytes) -> None:
        if self._stop_event.is_set() or not wav_bytes:
            return
        with self._lock:
            generation = self._generation
        try:
            self._queue.put_nowait((wav_bytes, generation))
        except queue.Full:
            self.on_error(self.side, "Salida saturada: se omitió un fragmento de audio.")

    def _play(self, wav_bytes: bytes, generation: int) -> None:
        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
                rate, channels, width = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
                if width != 2 or wav.getcomptype() != "NONE":
                    raise ValueError("Se esperaba audio PCM de 16 bits.")
                pcm = wav.readframes(wav.getnframes())
            device = self.device_provider() or "@DEFAULT_SINK@"
            fmt = (rate, channels, device)
            with self._lock:
                if self._stop_event.is_set() or generation != self._generation:
                    return
                proc = self._proc
                if proc is not None and (proc.poll() is not None or self._format != fmt):
                    if proc.poll() is None:
                        proc.terminate()
                    proc.wait(timeout=1)
                    if proc.stdin:
                        proc.stdin.close()
                    proc = None
                if proc is None:
                    proc = subprocess.Popen(
                        self.io.playback_command(device, rate, channels),
                        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, env=_clean_env(),
                    )
                    self._proc, self._format = proc, fmt
            step = max(1, int(rate * PLAY_SLICE_S)) * channels * width
            for offset in range(0, len(pcm), step):
                if not self._wait_turn(generation):
                    return
                piece = pcm[offset:offset + step]
                self._set_playing(True)
                self._end = max(self._end, time.monotonic()) + len(piece) / (rate * channels * width)
                proc.stdin.write(piece)
                proc.stdin.flush()
                # Poco audio adelantado: así la pausa es casi inmediata.
                if not self._drain(proc, generation, self._end - PLAY_LEAD_S):
                    return
            # Solo se espera al final si no hay más audio: así las piezas van seguidas.
            self._drain(proc, generation, self._end + 0.04, until_next=True)
        except Exception as exc:
            with self._lock:
                cancelled = generation != self._generation or self._stop_event.is_set()
            if not cancelled:
                self.on_error(self.side, f"No se pudo reproducir el fragmento: {exc}")

    def _drain(self, proc, generation: int, until: float, until_next: bool = False) -> bool:
        while time.monotonic() < until and not (until_next and self._queue.qsize()) \
                and not self._stop_event.wait(0.02):
            with self._lock:
                if generation != self._generation:
                    return False
            if proc.poll() is not None:
                raise OSError("La salida PCM terminó inesperadamente.")
        return True

    def interrupt(self) -> None:
        super().interrupt()
        with self._lock:
            proc, self._proc = self._proc, None
            self._format = None
            self._end = 0.0
        if proc is not None and proc.stdin is not None:
            # El proceso ya terminó; cerrar stdin no puede bloquear al escritor.
            try:
                proc.stdin.close()
            except OSError:
                pass


@dataclass
class _LiveTurn:
    """Frase abierta en modo simultáneo."""

    audio: bytes = b""
    state: dict[str, Any] | None = None
    event_id: int | None = None
    cfg: dict[str, Any] = field(default_factory=dict)  # ajustes con los que empezó
    began: float = 0.0  # cuándo se empezó a decir
    latency_ms: int | None = None  # desde entonces hasta la primera voz traducida


class AudioBridge:
    """Motor de conversación manos libres para los dos lados de una llamada."""

    def __init__(
        self,
        store: ConfigStore,
        *,
        audio: VirtualAudioManager | None = None,
        pipeline: Callable[[], local_pipeline.LocalPipeline] = local_pipeline.get_default_pipeline,
        io: Any = audio_io,  # órdenes de captura y reproducción; las medidas usan otras
    ) -> None:
        self.store = store
        self.io = io
        self.audio = audio or create_audio_manager(store.get)
        self._pipeline = pipeline
        self._lock = threading.RLock()
        self._running = False
        self._turn_errors = {"a": "", "b": ""}  # último fallo sin resolver de cada lado
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._capture_procs: dict[str, subprocess.Popen[bytes] | None] = {"a": None, "b": None}
        self._playbacks: dict[str, PlaybackWorker] = {}
        self._job_queue: queue.Queue[tuple[str, bytes, int, dict[str, Any]] | None] = queue.Queue()
        self._remote_queue: queue.Queue = queue.Queue()
        # Lados en modo simultáneo: (época, voz nueva, fin de la intervención, cuándo se capturó)
        self._live: dict[str, queue.Queue] = {}
        self._live_notice = ""
        self._events: deque[dict[str, Any]] = deque(maxlen=MAX_EVENTS)
        self._next_event_id = 1
        self._levels = {"a": 0.0, "b": 0.0}
        self._capturing = {"a": False, "b": False}
        self._talking = False  # hablas tú
        self._muted = threading.Event()
        self._processing = {"a": 0, "b": 0}
        self._playing = {"a": False, "b": False}
        self._last_latency: dict[str, int | None] = {"a": None, "b": None}
        self._side_errors = {"a": "", "b": ""}
        self._started_at = 0.0
        self._epochs = {"a": 0, "b": 0}
        self._work_dir = Path(tempfile.gettempdir()) / "seamless-driver"

    # -- estado ---------------------------------------------------------------

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    def _set_playing(self, side: str, value: bool) -> None:
        with self._lock:
            self._playing[side] = bool(value)

    def _set_side_error(self, side: str, message: str) -> None:
        with self._lock:
            if self._side_errors[side] != message:
                self._side_errors[side] = message

    def _create_event(self, side: str, cfg: dict[str, Any]) -> int:
        source_lang = cfg["language_a"] if side == "a" else cfg["language_b"]
        target_lang = cfg["language_b"] if side == "a" else cfg["language_a"]
        with self._lock:
            event_id = self._next_event_id
            self._next_event_id += 1
            self._events.append(
                {
                    "id": event_id,
                    "side": side,
                    "status": "processing",
                    "source_lang": source_lang,
                    "target_lang": target_lang,
                    "source_text": "",
                    "translated_text": "",
                    "latency_ms": None,
                    "audio_ready": False,
                    "pipeline": "",
                    "warnings": [],
                    "error": "",
                    "ts": time.time(),
                }
            )
        return event_id

    def _update_event(self, event_id: int, **fields: Any) -> None:
        with self._lock:
            for event in self._events:
                if event["id"] == event_id:
                    event.update(fields)
                    return

    def _drop_event(self, event_id: int) -> None:
        with self._lock:
            for event in self._events:
                if event["id"] == event_id:
                    self._events.remove(event)
                    return

    def set_muted(self, muted: bool) -> None:
        """Apaga o enciende tu micrófono. Apagado, el sistema deja de capturarlo."""
        if not muted:
            self._muted.clear()
            return
        self._muted.set()
        with self._lock:
            proc = self._capture_procs.get("a")
            self._levels["a"] = 0.0
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            running = self._running
            sides: dict[str, dict[str, Any]] = {}
            for side in ("a", "b"):
                if not running:
                    state = "idle"
                elif self._playing[side]:
                    state = "speaking"
                elif self._processing[side] > 0:
                    state = "processing"
                elif self._capturing[side]:
                    state = "capturing"
                else:
                    state = "listening"
                sides[side] = {
                    "state": state,
                    "latency_ms": self._last_latency[side],
                    "error": self._side_errors[side],
                }
            turns = []
            for event in self._events:
                copy = dict(event)
                copy["warnings"] = list(event.get("warnings") or [])
                turns.append(copy)
            queued = (self._job_queue.qsize() + self._remote_queue.qsize()
                      + sum(self._processing.values()))
            return {
                "running": running,
                "status": "running" if running else "stopped",
                "muted": self._muted.is_set(),
                "error": self._turn_errors["a"] or self._turn_errors["b"],
                "levels": {side: round(float(self._levels[side]), 3) for side in ("a", "b")},
                "sides": sides,
                "turns": turns,
                "next_turn_id": self._next_event_id,
                "queued": queued,
                "uptime_s": round(time.monotonic() - self._started_at, 1) if running else 0,
            }

    def live_pending(self) -> bool:
        """Queda voz sin leer en modo simultáneo."""
        return any(live.qsize() for live in self._live.values())

    def clear_turns(self) -> None:
        with self._lock:
            self._events.clear()

    # -- arranque y parada ----------------------------------------------------

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._turn_errors = {"a": "", "b": ""}
            self._side_errors = {"a": "", "b": ""}
            self._levels = {"a": 0.0, "b": 0.0}
            self._capturing = {"a": False, "b": False}
            self._processing = {"a": 0, "b": 0}
            self._playing = {"a": False, "b": False}
            self._capture_procs = {"a": None, "b": None}

        for binary in self.io.required_binaries():
            if shutil.which(binary) is None:
                raise AudioBridgeError(
                    f"no se encontró '{binary}'; instala pulseaudio-utils"
                )

        status = self.audio.ensure_virtual_devices()
        if not status.get("ready"):
            error = status.get("error") or "no se pudieron crear los dispositivos virtuales"
            raise AudioBridgeError(error)

        cfg = self.store.get()
        try:
            self._pipeline().check(cfg)
        except local_pipeline.LocalPipelineError as exc:
            raise AudioBridgeError(str(exc)) from exc
        stop_event = threading.Event()
        with self._lock:
            self._stop_event = stop_event
            self._job_queue = queue.Queue(maxsize=MAX_PENDING_JOBS)
            self._remote_queue = queue.Queue(maxsize=MAX_PENDING_JOBS)
            languages = {"a": (cfg["language_a"], cfg["language_b"]), "b": (cfg["language_b"], cfg["language_a"])}
            self._live = {side: queue.Queue(maxsize=int(LIVE_QUEUE_S * 1000 / FRAME_MS)) for side, pair in languages.items()
                          if cfg["simultaneous"] and local_pipeline.simultaneous_ready(cfg, *pair)}
            self._live_notice = LIVE_FALLBACK if cfg["simultaneous"] else ""
            playback_class = StreamingPlaybackWorker if cfg["streaming"] or self._live else PlaybackWorker
            self._work_dir.mkdir(parents=True, exist_ok=True)
            self._playbacks = {
                "a": playback_class(
                    "a",
                    device_provider=self.audio.mic_playback_device,
                    on_playing=self._set_playing,
                    on_error=self._set_side_error,
                    work_dir=self._work_dir,
                    io=self.io,
                ),
                "b": playback_class(
                    "b",
                    device_provider=lambda: self.store.get().get("physical_output")
                    or "@DEFAULT_SINK@",
                    on_playing=self._set_playing,
                    on_error=self._set_side_error,
                    work_dir=self._work_dir,
                    io=self.io,
                    hold=self._hold_remote,
                ),
            }
            self._running = True
            self._started_at = time.monotonic()
            threads: list[threading.Thread] = []
            # Un trabajador por lado: tu voz no retrasa la del interlocutor.
            for side, jobs in (("a", self._job_queue), ("b", self._remote_queue)):
                live = self._live.get(side)
                threads.append(threading.Thread(
                    target=self._worker_loop if live is None else self._follow_loop,
                    args=(stop_event, jobs) if live is None else (stop_event, side, live),
                    name=f"seamless-worker-{side}", daemon=True,
                ))
            for side, source, threshold_key in (
                ("a", cfg.get("physical_mic") or "@DEFAULT_SOURCE@", "vad_threshold"),
                ("b", self.audio.call_capture_source(), "remote_vad_threshold"),
            ):
                thread = threading.Thread(
                    target=self._capture_loop,
                    args=(side, source, cfg, float(cfg[threshold_key]), stop_event),
                    name=f"seamless-capture-{side}",
                    daemon=True,
                )
                threads.append(thread)
            self._threads = threads
            for playback in self._playbacks.values():
                playback.start()
            for thread in threads:
                thread.start()
        threading.Thread(target=self._warmup, args=(cfg,), name="seamless-warmup", daemon=True).start()

    def _hold_remote(self) -> bool:
        """En modo «wait» la traducción remota calla mientras hablas."""
        return self._talking and self.store.get().get("overlap", "wait") == "wait"

    def _warmup(self, cfg: dict[str, Any]) -> None:
        try:
            self._pipeline().warmup(cfg)
        except local_pipeline.LocalPipelineError as exc:
            print(f"[seamless-bridge] precarga local: {exc}", file=sys.stderr)

    def stop(self) -> None:
        with self._lock:
            if not self._running:
                return
            self._running = False
            stop_event = self._stop_event
            procs = list(self._capture_procs.values())
            playbacks = list(self._playbacks.values())
            threads = list(self._threads)
            job_queues = (self._job_queue, self._remote_queue)
            stop_event.set()
        for proc in procs:
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
        for playback in playbacks:
            playback.stop()
        for jobs in job_queues:
            try:
                jobs.put_nowait(None)
            except queue.Full:
                pass
        for thread in threads:
            if thread is not threading.current_thread() and thread.is_alive():
                thread.join(timeout=1.5)
        with self._lock:
            self._capture_procs = {"a": None, "b": None}
            self._capturing = {"a": False, "b": False}
            self._processing = {"a": 0, "b": 0}
            self._playing = {"a": False, "b": False}
            self._levels = {"a": 0.0, "b": 0.0}
            self._playbacks = {}
            self._threads = []
            if self._running is False:
                self._last_latency = {
                    "a": self._last_latency.get("a"),
                    "b": self._last_latency.get("b"),
                }

    def restart(self) -> None:
        self.stop()
        self.start()

    # -- captura --------------------------------------------------------------

    def _capture_loop(
        self,
        side: str,
        source: str,
        cfg: dict[str, Any],
        threshold: float,
        stop_event: threading.Event,
    ) -> None:
        live = self._live.get(side)
        segmenter = LiveSegmenter(
            threshold=threshold, silence_ms=int(cfg["stream_silence_ms"]),
            min_utterance_ms=int(cfg["min_utterance_ms"]),
        ) if live is not None else VadSegmenter(
            threshold=threshold,
            silence_ms=int(cfg["stream_silence_ms"] if cfg.get("streaming", True) else cfg["silence_ms"]),
            min_utterance_ms=int(cfg["min_utterance_ms"]),
            max_utterance_ms=min(int(cfg["max_utterance_ms"]), int(cfg["stream_chunk_ms"]))
            if cfg.get("streaming", True) else int(cfg["max_utterance_ms"]),
            streaming=bool(cfg.get("streaming", True)),
        )
        cmd = self.io.capture_command(source, side, SAMPLE_RATE, CHANNELS)
        muted = self._muted.is_set if side == "a" else lambda: False
        while not stop_event.is_set():
            if muted():
                stop_event.wait(0.05)
                continue
            proc: subprocess.Popen[bytes] | None = None
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env=_clean_env(),
                )
                with self._lock:
                    self._capture_procs[side] = proc
                assert proc.stdout is not None
                while not stop_event.is_set() and not muted():
                    frame = proc.stdout.read(FRAME_BYTES)
                    if not frame:
                        break
                    if len(frame) < FRAME_BYTES:
                        continue
                    self._set_side_error(side, "")
                    rms = pcm16_rms(frame)
                    level = min(1.0, rms / 0.12)
                    with self._lock:
                        previous = self._levels[side]
                        if segmenter.capturing or rms >= threshold:
                            self._levels[side] = max(level, previous * 0.72)
                        else:
                            self._levels[side] = previous * 0.6
                    was_talking = segmenter.talking
                    utterance = None
                    if live is None:
                        utterance = segmenter.feed(frame, rms)
                    else:
                        fresh, ended = segmenter.follow(frame, rms)
                        if fresh or ended:
                            self._put_live(side, live, fresh, ended)
                    with self._lock:
                        self._capturing[side] = segmenter.capturing
                        if side == "a":
                            self._talking = segmenter.talking
                    if (side == "a" and segmenter.talking and not was_talking
                            and self.store.get().get("overlap", "wait") == "interrupt"):
                        with self._lock:
                            self._epochs["b"] += 1
                        playback_b = self._playbacks.get("b")
                        if playback_b is not None:
                            playback_b.interrupt()
                    if utterance is not None:
                        self._submit(side, utterance, segmenter.partial, stop_event)
                if muted():  # lo dicho antes de silenciar se traduce
                    utterance = segmenter.flush()
                    if utterance is not None and live is not None:
                        self._put_live(side, live, b"", True)
                    elif utterance is not None:
                        self._submit(side, utterance, False, stop_event)
            except FileNotFoundError:
                self._set_side_error(side, "no se encontró 'parec' en el sistema")
                stop_event.wait(0.8)
            except Exception as exc:  # pragma: no cover - red de seguridad del hilo
                if not stop_event.is_set():
                    self._set_side_error(side, f"error capturando {side}: {exc}")
                    stop_event.wait(0.6)
            finally:
                if proc is not None:
                    try:
                        exited = proc.poll()
                        if exited is None:
                            proc.terminate()
                            proc.wait(timeout=0.4)
                            exited = proc.returncode
                    except Exception:
                        exited = -1
                        try:
                            proc.kill()
                        except Exception:
                            pass
                    with self._lock:
                        self._capturing[side] = False
                        if side == "a":
                            self._talking = False
                        if self._capture_procs.get(side) is proc:
                            self._capture_procs[side] = None
                    if not stop_event.is_set() and not muted() and exited not in (0, None):
                        self._set_side_error(
                            side,
                            f"la captura de audio terminó (código {exited}); reintentando",
                        )
            if not stop_event.is_set() and not muted():
                # El proceso de captura terminó: puede ser una fuente ausente o
                # un reinicio de PipeWire; se reintenta con una pequeña espera.
                stop_event.wait(0.7)

    def _submit(self, side: str, utterance: bytes, partial: bool, stop_event: threading.Event) -> None:
        """Encola un fragmento. Vacío: la frase troceada terminó sin más voz."""
        cfg = self.store.get()
        cfg["_captured_at"] = time.monotonic()
        cfg["_partial"] = partial
        event_id = self._create_event(side, cfg)
        with self._lock:
            if stop_event.is_set():
                return
            cfg["_epoch"] = self._epochs[side]
            jobs = self._job_queue if side == "a" else self._remote_queue
            try:
                jobs.put_nowait((side, pcm16_to_wav(utterance) if utterance else b"", event_id, cfg))
            except queue.Full:
                self._update_event(
                    event_id, status="error",
                    error="Traducción saturada: se omitió este fragmento.",
                )

    # -- trabajador de traducción --------------------------------------------

    def _worker_loop(self, stop_event: threading.Event, jobs: queue.Queue | None = None) -> None:
        jobs = self._job_queue if jobs is None else jobs
        carry, carry_epoch = "", 0  # final de frase que espera al siguiente fragmento
        while not stop_event.is_set():
            try:
                job = jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            if job is None:
                jobs.task_done()
                break
            side, wav, event_id, cfg = job
            epoch = cfg.get("_epoch", self._epochs[side])
            def cancelled():
                return stop_event.is_set() or epoch != self._epochs[side]
            partial = bool(cfg.get("_partial"))
            if carry_epoch != epoch:
                carry, carry_epoch = "", epoch
            if not wav and not carry:
                self._drop_event(event_id)
                jobs.task_done()
                continue
            emitted = False
            def emit(audio):
                nonlocal emitted
                with self._lock:
                    if cancelled():
                        raise AudioBridgeError("Fragmento cancelado por interrupción.")
                    playback = self._playbacks.get(side)
                    if playback is not None:
                        playback.enqueue(audio)
                    if not emitted:
                        self._update_event(
                            event_id, audio_ready=True,
                            first_audio_queued_ms=round(
                                (time.monotonic() - cfg.get("_captured_at", started)) * 1000
                            ),
                        )
                    emitted = True
            with self._lock:
                self._processing[side] += 1
            try:
                if cancelled():
                    self._update_event(event_id, status="cancelled")
                    continue
                languages = cfg["language_a"], cfg["language_b"]
                source_lang, target_lang = languages if side == "a" else reversed(languages)
                started = time.monotonic()
                playback = self._playbacks.get(side)
                late = playback.backlog() if isinstance(playback, StreamingPlaybackWorker) else 0.0
                result = self._pipeline().converse(
                    wav, source_lang=source_lang, target_lang=target_lang, cfg=cfg,
                    clone=side == "a", improve=side == "a",  # solo cambia lo que dices tú
                    on_audio=emit if cfg.get("streaming", True) else None,
                    prefix=carry, partial=partial,
                    # Con retraso acumulado se habla algo más deprisa, sin que suene raro.
                    speed=1 + min(0.2, max(0.0, late - 2) / 20),
                )
                carry = result.carry
                if cancelled():
                    self._update_event(event_id, status="cancelled")
                    continue
                if not (emitted or result.audio or result.translated_text):  # todo espera al siguiente fragmento
                    self._drop_event(event_id)
                    continue
                if not emitted and result.audio:
                    emit(result.audio)
                latency = result.latency_ms or round((time.monotonic() - started) * 1000)
                with self._lock:
                    self._last_latency[side] = latency
                    self._side_errors[side] = self._turn_errors[side] = ""
                self._update_event(
                    event_id,
                    audio_ready=True,
                    pipeline=result.engines,
                    latency_ms=latency,
                    source_text=result.source_text,
                    translated_text=result.translated_text,
                    status="done",
                    warnings=[*result.warnings, *([self._live_notice] if self._live_notice else [])],
                    error="",
                )
            except local_pipeline.NothingHeard:
                self._drop_event(event_id)
            except Exception as exc:
                if not partial:
                    carry = ""
                if cancelled():
                    self._update_event(event_id, status="cancelled")
                    continue
                message = str(exc) or exc.__class__.__name__
                with self._lock:
                    self._side_errors[side] = message
                    self._turn_errors[side] = message
                self._update_event(event_id, status="error", error=message)
                print(
                    f"[seamless-bridge] error en turno {event_id} ({side}): {message}",
                    file=sys.stderr,
                )
            finally:
                with self._lock:
                    if self._stop_event is stop_event:
                        self._processing[side] = max(0, self._processing[side] - 1)
                jobs.task_done()

    # -- modo simultáneo ------------------------------------------------------

    def _put_live(self, side: str, live: queue.Queue, fresh: bytes, ended: bool) -> None:
        item = (self._epochs[side], fresh, ended, time.monotonic())
        while True:
            try:
                return live.put_nowait(item)
            except queue.Full:
                try:
                    live.get_nowait()
                except queue.Empty:
                    pass

    def _follow_loop(self, stop_event: threading.Event, side: str, live: queue.Queue) -> None:
        """Relee la frase abierta mientras crece y pronuncia lo que ya es seguro."""
        turn = _LiveTurn()
        fresh, epoch, held = b"", self._epochs[side], None
        while not stop_event.is_set():
            if epoch != self._epochs[side]:  # interrumpido: lo pendiente se pierde, como en los otros modos
                self._close_live(turn, "cancelled")
                turn, fresh, epoch = _LiveTurn(), b"", self._epochs[side]
            try:
                item, held = held or live.get(timeout=0.2), None
            except queue.Empty:
                continue
            item_epoch, pcm, ended, heard_at = item
            if item_epoch != epoch:
                if item_epoch > epoch:
                    held = item
                continue
            fresh += pcm
            if not ended and len(fresh) < LIVE_STEP_S * SAMPLE_RATE * SAMPLE_WIDTH:
                continue
            # Si el motor va retrasado se lee de una vez lo que haya esperando.
            while not ended and len(fresh) < LIVE_TAKE_S * SAMPLE_RATE * SAMPLE_WIDTH:
                try:
                    item = live.get_nowait()
                except queue.Empty:
                    break
                if item[0] != epoch:
                    held = item  # ya es de la intervención siguiente
                    break
                _epoch, pcm, ended, heard_at = item
                fresh += pcm
            turn.audio += fresh
            fresh = b""
            with self._lock:
                self._processing[side] += 1
            try:
                turn = self._follow_step(stop_event, side, turn, epoch, ended, heard_at,
                                         late=live.qsize() * FRAME_MS / 1000)
            finally:
                with self._lock:
                    if self._stop_event is stop_event:
                        self._processing[side] = max(0, self._processing[side] - 1)
        self._close_live(turn, "cancelled")

    def _follow_step(self, stop_event: threading.Event, side: str, turn: _LiveTurn, epoch: int, final: bool,
                     heard_at: float, late: float) -> _LiveTurn:
        final = final or len(turn.audio) >= LIVE_OPEN_S * SAMPLE_RATE * SAMPLE_WIDTH

        def cancelled() -> bool:
            return stop_event.is_set() or epoch != self._epochs[side]

        while turn.audio:
            if turn.event_id is None:
                # Un cambio en Ajustes se aplica en la frase siguiente, no a mitad de esta.
                turn.cfg = {**self.store.get(), "asr_engine": "parakeet"}
            cfg = turn.cfg
            source_lang, target_lang = cfg["language_a"], cfg["language_b"]
            if side == "b":
                source_lang, target_lang = target_lang, source_lang
            if turn.event_id is None:
                turn.event_id = self._create_event(side, cfg)
                turn.began = heard_at - len(turn.audio) / (SAMPLE_RATE * SAMPLE_WIDTH)
            playback = self._playbacks.get(side)
            backlog = playback.backlog() if isinstance(playback, StreamingPlaybackWorker) else 0.0

            def emit(audio: bytes, turn: _LiveTurn = turn) -> None:
                with self._lock:
                    if cancelled():
                        raise AudioBridgeError("Fragmento cancelado por interrupción.")
                    if playback is not None:
                        playback.enqueue(audio)
                    if turn.latency_ms is None:
                        turn.latency_ms = self._last_latency[side] = round((time.monotonic() - turn.began) * 1000)

            try:
                step = self._pipeline().follow(
                    pcm16_to_wav(turn.audio), source_lang=source_lang, target_lang=target_lang, cfg=cfg,
                    state=turn.state, final=final, clone=side == "a", improve=side == "a",
                    on_audio=emit,
                    min_words=LIVE_WORDS_AHEAD if backlog > LIVE_AHEAD_S else LIVE_WORDS,
                    speed=1 + min(0.2, max(0.0, backlog - 2) / 20),
                )
            except Exception as exc:
                if cancelled():
                    self._close_live(turn, "cancelled")
                    return _LiveTurn()
                message = str(exc) or exc.__class__.__name__
                with self._lock:
                    self._side_errors[side] = self._turn_errors[side] = message
                self._update_event(turn.event_id, status="error", error=message, live=False)
                print(f"[seamless-bridge] error en simultáneo ({side}): {message}", file=sys.stderr)
                return _LiveTurn()
            if cancelled():
                self._close_live(turn, "cancelled")
                return _LiveTurn()
            warnings = list(step.warnings)
            if late > LIVE_LATE_S:
                warnings.append(LIVE_LATE)
            self._update_event(
                turn.event_id, source_text=step.source_text, translated_text=step.translated_text,
                pipeline=step.engines, latency_ms=turn.latency_ms, audio_ready=turn.latency_ms is not None,
                live=not step.closed, warnings=warnings, status="done" if step.closed else "processing",
            )
            if not step.closed:
                turn.state = step.state
                return turn
            if not step.source_text:
                self._drop_event(turn.event_id)
            else:
                with self._lock:
                    self._side_errors[side] = self._turn_errors[side] = ""
            # La frase siguiente empieza con el audio que quedó detrás del corte.
            cut = int(step.cut_s * SAMPLE_RATE) * SAMPLE_WIDTH
            turn = _LiveTurn(audio=b"" if final and not step.more else turn.audio[cut:], state=step.state)
            if not final:
                if not (step.state or {}).get("heard"):
                    turn.audio = b""
                return turn
        return _LiveTurn()

    def _close_live(self, turn: _LiveTurn, status: str) -> None:
        if turn.event_id is not None:
            self._update_event(turn.event_id, status=status, live=False)
