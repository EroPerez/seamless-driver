#!/usr/bin/env python3
"""Captura y reproducción de audio en Linux, Windows y macOS.

En Linux se usan ``parec``, ``pacat`` y ``paplay``. En Windows y macOS este
mismo archivo se ejecuta como proceso auxiliar (PortAudio, mediante
``sounddevice``) y se comporta igual: PCM s16le por stdout o stdin, y se corta
al terminar el proceso.
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

import argparse
import sys
import wave

LINUX = sys.platform.startswith("linux")


def required_binaries() -> tuple[str, ...]:
    return ("parec", "paplay", "pacat") if LINUX else ()


def _helper(*args: str) -> list[str]:
    return [sys.executable, __file__, *args]


def capture_command(source: str, side: str, rate: int, channels: int) -> list[str]:
    if not LINUX:
        return _helper("record", f"--device={source}", f"--rate={rate}", f"--channels={channels}")
    return [
        "parec", "--raw", "--format=s16le", f"--rate={rate}", f"--channels={channels}",
        "--latency-msec=20", "--process-time-msec=20", f"--device={source}",
        "--client-name=Seamless Driver", f"--stream-name=Seamless Driver {side}",
    ]


def playback_command(device: str, rate: int, channels: int) -> list[str]:
    if not LINUX:
        return _helper("play", f"--device={device}", f"--rate={rate}", f"--channels={channels}")
    return [
        "pacat", "--playback", "--raw", "--format=s16le", f"--rate={rate}",
        f"--channels={channels}", "--latency-msec=40", f"--device={device}",
    ]


def file_command(path: str, device: str) -> list[str]:
    if not LINUX:
        return _helper("play-file", f"--device={device}", path)
    return ["paplay", f"--device={device}", path]


def _devices(kind: str) -> list[tuple[int, str]]:
    import sounddevice

    # Solo la API predeterminada del sistema, para no listar duplicados.
    api = sounddevice.query_hostapis(sounddevice.default.hostapi)
    found = []
    for index in api["devices"]:
        info = sounddevice.query_devices(index)
        if info[f"max_{kind}_channels"] > 0:
            found.append((index, info["name"]))
    return found


def device_names(kind: str) -> list[str]:
    """``kind`` es "input" u "output"."""
    return [name for _index, name in _devices(kind)]


def _resolve(device: str, kind: str) -> int | None:
    if not device or device.startswith("@"):
        return None  # predeterminado del sistema
    devices = _devices(kind)
    for matches in (lambda name: name == device, lambda name: device.lower() in name.lower()):
        for index, name in devices:
            if matches(name):
                return index
    raise SystemExit(f"No existe el dispositivo de audio: {device}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("record", "play", "play-file"))
    parser.add_argument("path", nargs="?")
    parser.add_argument("--device", default="")
    parser.add_argument("--rate", type=int, default=16000)
    parser.add_argument("--channels", type=int, default=1)
    args = parser.parse_args(argv)
    import sounddevice

    if args.mode == "record":
        frames = args.rate // 50  # 20 ms
        with sounddevice.RawInputStream(
            samplerate=args.rate, channels=args.channels, dtype="int16",
            blocksize=frames, device=_resolve(args.device, "input"),
        ) as stream:
            while True:
                data, _overflowed = stream.read(frames)
                try:
                    sys.stdout.buffer.write(bytes(data))
                    sys.stdout.buffer.flush()
                except (BrokenPipeError, OSError):
                    return 0

    rate, channels = args.rate, args.channels
    if args.mode == "play-file":
        source = wave.open(args.path, "rb")
        rate, channels = source.getframerate(), source.getnchannels()
        read = lambda: source.readframes(rate // 50)  # noqa: E731
    else:
        read = lambda: sys.stdin.buffer.read1(4096)  # noqa: E731
    with sounddevice.RawOutputStream(
        samplerate=rate, channels=channels, dtype="int16",
        device=_resolve(args.device, "output"),
    ) as stream:
        width = 2 * channels
        pending = b""
        while chunk := read():
            pending += chunk
            usable = len(pending) - len(pending) % width
            if usable:
                stream.write(pending[:usable])
                pending = pending[usable:]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
