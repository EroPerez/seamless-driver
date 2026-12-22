#!/usr/bin/env python3
"""Puente de audio bidireccional para llamadas con dos lados y VAD.

Flujo de un turno:

* Lado ``a`` (tú): se captura el micrófono físico, el VAD cierra la frase y se
  traduce con SeamlessM4T (S2ST o cascada). El audio traducido se reproduce en
  ``seamless_driver_mic_sink``, cuyo monitor alimenta el micrófono virtual
  ``Seamless-Driver-Mic`` que ve la app de llamadas.
* Lado ``b`` (llamada): se captura el monitor de ``Seamless-Driver-Call``, se
  detecta la voz remota y su traducción se reproduce en la salida física del
  usuario (auriculares/altavoz).

Las peticiones se procesan en un hilo trabajador y los subtítulos (ASR + T2TT)
se completan después de encolar el audio para no bloquear la reproducción.
"""

from __future__ import annotations

import io
import math
import os
import queue
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import wave
from array import array
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from seamless_driver import ConfigStore, SeamlessDriver
from virtual_audio import (
    CALL_SINK,
    MIC_SINK,
    VirtualAudioManager,
    _clean_env,
)

SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2
FRAME_MS = 20
FRAME_BYTES = SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH * FRAME_MS // 1000
MAX_EVENTS = 80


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
    posterior (o alcanza el máximo configurado).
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
    ) -> None:
        self.threshold = float(threshold)
        self.silence_ms = int(silence_ms)
        self.min_utterance_ms = int(min_utterance_ms)
        self.max_utterance_ms = int(max_utterance_ms)
        self.frame_ms = int(frame_ms)
        pre_roll_frames = max(1, math.ceil(pre_roll_ms / max(1, frame_ms)))
        self._pre_roll: deque[bytes] = deque(maxlen=pre_roll_frames)
        self._frames: list[bytes] = []
        self.capturing = False
        self._voiced_ms = 0
        self._silence_acc = 0
        self._total_ms = 0
        self._last_voice_index = 0

    def reset(self) -> None:
        self._pre_roll.clear()
        self._frames = []
        self.capturing = False
        self._voiced_ms = 0
        self._silence_acc = 0
        self._total_ms = 0
        self._last_voice_index = 0

    def _finish(self) -> bytes:
        limit = self._last_voice_index if self._last_voice_index > 0 else len(self._frames)
        pcm = b"".join(self._frames[:limit])
        self.reset()
        return pcm

    def feed(self, pcm_frame: bytes, rms: float) -> bytes | None:
        """Consume un frame; devuelve PCM si se cierra una intervención."""
        frame = bytes(pcm_frame)
        if not self.capturing:
            self._pre_roll.append(frame)
            if rms >= self.threshold:
                self.capturing = True
                self._frames = list(self._pre_roll)
                self._voiced_ms = self.frame_ms
                self._silence_acc = 0
                self._total_ms = len(self._frames) * self.frame_ms
                self._last_voice_index = len(self._frames)
            return None

        self._frames.append(frame)
        self._total_ms += self.frame_ms
        if rms >= self.threshold * 0.75:
            self._voiced_ms += self.frame_ms
            self._silence_acc = 0
            self._last_voice_index = len(self._frames)
        else:
            self._silence_acc += self.frame_ms

        if self._silence_acc >= self.silence_ms:
            if self._voiced_ms >= self.min_utterance_ms:
                return self._finish()
            self.reset()
            return None
        if self._total_ms >= self.max_utterance_ms:
            if self._voiced_ms >= self.min_utterance_ms:
                return self._finish()
            self.reset()
        return None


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
    ) -> None:
        self.side = side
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
        if self._stop_event.is_set():
            return
        path = self.work_dir / f"play-{self.side}-{uuid.uuid4().hex}.wav"
        try:
            path.write_bytes(wav_bytes)
            device = self.device_provider() or "@DEFAULT_SINK@"
            with self._lock:
                if self._stop_event.is_set() or generation != self._generation:
                    return
                self._set_playing(True)
                proc = subprocess.Popen(
                    ["paplay", f"--device={device}", str(path)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=_clean_env(),
                )
                self._proc = proc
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


class AudioBridge:
    """Motor de conversación manos libres para los dos lados de una llamada."""

    def __init__(
        self,
        store: ConfigStore,
        *,
        audio: VirtualAudioManager | None = None,
        driver_factory: Callable[[dict[str, Any]], SeamlessDriver] = SeamlessDriver.from_config,
    ) -> None:
        self.store = store
        self.audio = audio or VirtualAudioManager()
        self._driver_factory = driver_factory
        self._lock = threading.RLock()
        self._running = False
        self._last_error = ""
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._capture_procs: dict[str, subprocess.Popen[bytes] | None] = {"a": None, "b": None}
        self._playbacks: dict[str, PlaybackWorker] = {}
        self._job_queue: queue.Queue[tuple[str, bytes, int, dict[str, Any]] | None] = queue.Queue()
        self._worker_thread: threading.Thread | None = None
        self._subtitle_executor: ThreadPoolExecutor | None = None
        self._events: deque[dict[str, Any]] = deque(maxlen=MAX_EVENTS)
        self._next_event_id = 1
        self._levels = {"a": 0.0, "b": 0.0}
        self._capturing = {"a": False, "b": False}
        self._processing = {"a": 0, "b": 0}
        self._playing = {"a": False, "b": False}
        self._last_latency: dict[str, int | None] = {"a": None, "b": None}
        self._side_errors = {"a": "", "b": ""}
        self._started_at = 0.0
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

    def _append_warning(self, event_id: int, message: str) -> None:
        with self._lock:
            for event in self._events:
                if event["id"] == event_id:
                    warnings = list(event.get("warnings") or [])
                    warnings.append(message)
                    event["warnings"] = warnings
                    return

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
            queued = self._job_queue.qsize() + sum(self._processing.values())
            return {
                "running": running,
                "status": "running" if running else "stopped",
                "error": self._last_error,
                "levels": {side: round(float(self._levels[side]), 3) for side in ("a", "b")},
                "sides": sides,
                "turns": turns,
                "next_turn_id": self._next_event_id,
                "queued": queued,
                "uptime_s": round(time.monotonic() - self._started_at, 1) if running else 0,
            }

    def clear_turns(self) -> None:
        with self._lock:
            self._events.clear()

    # -- arranque y parada ----------------------------------------------------

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._last_error = ""
            self._side_errors = {"a": "", "b": ""}
            self._levels = {"a": 0.0, "b": 0.0}
            self._capturing = {"a": False, "b": False}
            self._processing = {"a": 0, "b": 0}
            self._playing = {"a": False, "b": False}
            self._capture_procs = {"a": None, "b": None}

        for binary in ("parec", "paplay"):
            if shutil.which(binary) is None:
                raise AudioBridgeError(
                    f"no se encontró '{binary}'; instala pulseaudio-utils"
                )

        status = self.audio.ensure_virtual_devices()
        if not status.get("ready"):
            error = status.get("error") or "no se pudieron crear los dispositivos virtuales"
            raise AudioBridgeError(error)

        cfg = self.store.get()
        stop_event = threading.Event()
        with self._lock:
            self._stop_event = stop_event
            self._job_queue = queue.Queue()
            self._work_dir.mkdir(parents=True, exist_ok=True)
            self._playbacks = {
                "a": PlaybackWorker(
                    "a",
                    device_provider=lambda: MIC_SINK,
                    on_playing=self._set_playing,
                    on_error=self._set_side_error,
                    work_dir=self._work_dir,
                ),
                "b": PlaybackWorker(
                    "b",
                    device_provider=lambda: self.store.get().get("physical_output")
                    or "@DEFAULT_SINK@",
                    on_playing=self._set_playing,
                    on_error=self._set_side_error,
                    work_dir=self._work_dir,
                ),
            }
            self._subtitle_executor = ThreadPoolExecutor(
                max_workers=2, thread_name_prefix="seamless-sub"
            )
            self._running = True
            self._started_at = time.monotonic()
            threads: list[threading.Thread] = []
            worker = threading.Thread(
                target=self._worker_loop, args=(stop_event,), name="seamless-worker", daemon=True
            )
            self._worker_thread = worker
            threads.append(worker)
            for side, source, threshold_key in (
                ("a", cfg.get("physical_mic") or "@DEFAULT_SOURCE@", "vad_threshold"),
                ("b", f"{CALL_SINK}.monitor", "remote_vad_threshold"),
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

    def stop(self) -> None:
        with self._lock:
            if not self._running:
                return
            self._running = False
            stop_event = self._stop_event
            procs = list(self._capture_procs.values())
            playbacks = list(self._playbacks.values())
            executor = self._subtitle_executor
            worker = self._worker_thread
            threads = list(self._threads)
            job_queue = self._job_queue
        stop_event.set()
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)
        for proc in procs:
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
        for playback in playbacks:
            playback.stop()
        try:
            job_queue.put_nowait(None)
        except Exception:
            pass
        for thread in threads:
            if thread is not threading.current_thread() and thread.is_alive():
                thread.join(timeout=1.5)
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=1.5)
        with self._lock:
            self._capture_procs = {"a": None, "b": None}
            self._capturing = {"a": False, "b": False}
            self._processing = {"a": 0, "b": 0}
            self._playing = {"a": False, "b": False}
            self._levels = {"a": 0.0, "b": 0.0}
            self._playbacks = {}
            self._subtitle_executor = None
            self._worker_thread = None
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
        segmenter = VadSegmenter(
            threshold=threshold,
            silence_ms=int(cfg["silence_ms"]),
            min_utterance_ms=int(cfg["min_utterance_ms"]),
            max_utterance_ms=int(cfg["max_utterance_ms"]),
        )
        cmd = [
            "parec",
            "--raw",
            "--format=s16le",
            f"--rate={SAMPLE_RATE}",
            f"--channels={CHANNELS}",
            "--latency-msec=20",
            "--process-time-msec=20",
            f"--device={source}",
            "--client-name=Seamless Driver",
            f"--stream-name=Seamless Driver {side}",
        ]
        while not stop_event.is_set():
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
                while not stop_event.is_set():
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
                    was_capturing = segmenter.capturing
                    utterance = segmenter.feed(frame, rms)
                    now_capturing = segmenter.capturing
                    with self._lock:
                        self._capturing[side] = now_capturing
                    if not was_capturing and now_capturing and side == "a":
                        playback_b = self._playbacks.get("b")
                        if playback_b is not None:
                            playback_b.interrupt()
                    if utterance:
                        if len(utterance) < 2:
                            continue
                        wav = pcm16_to_wav(utterance)
                        turn_cfg = self.store.get()
                        event_id = self._create_event(side, turn_cfg)
                        with self._lock:
                            self._job_queue.put((side, wav, event_id, turn_cfg))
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
                        if self._capture_procs.get(side) is proc:
                            self._capture_procs[side] = None
                    if not stop_event.is_set() and exited not in (0, None):
                        self._set_side_error(
                            side,
                            f"la captura de audio terminó (código {exited}); reintentando",
                        )
            if not stop_event.is_set():
                # El proceso de captura terminó: puede ser una fuente ausente o
                # un reinicio de PipeWire; se reintenta con una pequeña espera.
                stop_event.wait(0.7)

    # -- trabajador de traducción --------------------------------------------

    def _side_target(self, side: str, cfg: dict[str, Any]) -> tuple[str, str, int]:
        if side == "a":
            return cfg["language_a"], cfg["language_b"], int(cfg["speaker_b"])
        return cfg["language_b"], cfg["language_a"], int(cfg["speaker_a"])

    def _worker_loop(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            try:
                job = self._job_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if job is None:
                self._job_queue.task_done()
                break
            side, wav, event_id, cfg = job
            with self._lock:
                self._processing[side] += 1
            try:
                source_lang, target_lang, speaker_id = self._side_target(side, cfg)
                driver = self._driver_factory(cfg)
                started = time.monotonic()
                result = driver.converse(
                    wav,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    speaker_id=speaker_id,
                    filename="turno.wav",
                    pipeline=cfg.get("pipeline", "s2st"),
                    fallback=bool(cfg.get("fallback", True)),
                    subtitles=False,
                )
                latency = result.latency_ms or round((time.monotonic() - started) * 1000)
                with self._lock:
                    self._last_latency[side] = latency
                    self._side_errors[side] = ""
                has_text = bool(result.source_text or result.translated_text)
                needs_subtitles = bool(cfg.get("subtitles", True)) and not has_text
                self._update_event(
                    event_id,
                    audio_ready=True,
                    pipeline=result.pipeline,
                    latency_ms=latency,
                    source_text=result.source_text,
                    translated_text=result.translated_text,
                    status="subtitling" if needs_subtitles else "done",
                    warnings=list(result.warnings),
                    error="",
                )
                with self._lock:
                    playback = self._playbacks.get(side)
                if playback is not None and result.audio:
                    playback.enqueue(result.audio)
                if needs_subtitles:
                    with self._lock:
                        executor = self._subtitle_executor
                    if executor is not None:
                        executor.submit(
                            self._finish_subtitles,
                            driver,
                            wav,
                            event_id,
                            source_lang,
                            target_lang,
                        )
                    else:
                        self._update_event(event_id, status="done")
            except Exception as exc:
                message = str(exc) or exc.__class__.__name__
                with self._lock:
                    self._side_errors[side] = message
                    self._last_error = message
                self._update_event(event_id, status="error", error=message)
                print(
                    f"[seamless-bridge] error en turno {event_id} ({side}): {message}",
                    file=sys.stderr,
                )
            finally:
                with self._lock:
                    self._processing[side] = max(0, self._processing[side] - 1)
                self._job_queue.task_done()

    def _finish_subtitles(
        self,
        driver: SeamlessDriver,
        wav: bytes,
        event_id: int,
        source_lang: str,
        target_lang: str,
    ) -> None:
        try:
            source_text, translated_text = driver.transcribe_turn(
                wav, source_lang=source_lang, target_lang=target_lang, filename="turno.wav"
            )
            self._update_event(
                event_id,
                source_text=source_text,
                translated_text=translated_text,
                status="done",
            )
        except Exception as exc:
            message = str(exc) or exc.__class__.__name__
            self._append_warning(event_id, f"Subtítulos no disponibles: {message}")
            self._update_event(event_id, status="done")
