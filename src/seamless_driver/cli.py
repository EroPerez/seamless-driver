#!/usr/bin/env python3
"""Traducción local desde la línea de comandos.

    python3 src/seamless_driver/cli.py translate "Hola" --from spa --to eng
    python3 src/seamless_driver/cli.py clone "Hola a todos" --reference mi-voz.wav --lang spa -o clon.wav
    python3 src/seamless_driver/cli.py speech entrada.wav --from spa --to eng -o salida.wav
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[1])

import argparse
import json
import sys
from pathlib import Path

from seamless_driver.core.config import ConfigStore
from seamless_driver.engines import local, openvoice


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seamless Driver en la línea de comandos")
    parser.add_argument("--config", type=Path, help="ruta alternativa de config.json")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="motores e idiomas instalados")
    translate = commands.add_parser("translate", help="traducir un texto")
    translate.add_argument("text")
    transcribe = commands.add_parser("transcribe", help="pasar un audio a texto")
    transcribe.add_argument("audio", type=Path)
    transcribe.add_argument("--lang", default="spa")
    speak = commands.add_parser("speak", help="pasar un texto a voz")
    speak.add_argument("text")
    speak.add_argument("--lang", default="spa")
    clone = commands.add_parser("clone", help="leer un texto imitando una voz, con OpenVoice")
    clone.add_argument("text")
    clone.add_argument("--reference", default="", help="WAV o MP3 con la voz (por defecto, la de Ajustes)")
    clone.add_argument("--lang", default="spa")
    clone.add_argument("--speed", type=float, default=1.0)
    speech = commands.add_parser("speech", help="traducir voz a voz")
    speech.add_argument("audio", type=Path)
    for command in (translate, speech):
        command.add_argument("--from", dest="source", default="spa")
        command.add_argument("--to", dest="target", default="eng")
    for command in (speak, clone, speech):
        command.add_argument("-o", "--output", type=Path, default=Path("voz.wav"))
    settings = commands.add_parser("config", help="ver o cambiar los ajustes")
    settings.add_argument("pairs", nargs="*", metavar="CLAVE=VALOR")
    args = parser.parse_args(argv)

    try:
        store = ConfigStore(args.config)
        cfg = store.get()
        engine = local.get_default_pipeline()
        if args.command == "config":
            if any("=" not in pair for pair in args.pairs):
                raise ValueError("cada ajuste se escribe como CLAVE=VALOR")
            if args.pairs:
                cfg = store.update(dict(pair.split("=", 1) for pair in args.pairs))
            print(json.dumps(cfg, indent=2, ensure_ascii=False))
        elif args.command == "status":
            info = local.status(cfg)
            print(json.dumps(info, indent=2, ensure_ascii=False))
            return 0 if info["available"] else 1
        elif args.command == "translate":
            print(engine.translate(args.text, source_lang=args.source, target_lang=args.target, cfg=cfg)[0])
        elif args.command == "transcribe":
            print(engine.transcribe(args.audio.read_bytes(), language=args.lang, cfg=cfg))
        elif args.command == "speak":
            args.output.write_bytes(engine.synthesize(args.text, language=args.lang, cfg=cfg)[0])
        elif args.command == "clone":
            args.output.write_bytes(openvoice.clone(
                args.text, cfg=cfg, voices=store.path.parent / "voices", target=args.lang,
                reference=args.reference, speed=args.speed))
        elif args.command == "speech":
            turn = engine.converse(args.audio.read_bytes(), source_lang=args.source, target_lang=args.target, cfg=cfg)
            args.output.write_bytes(turn.audio)
            print(f"{turn.source_text}\n{turn.translated_text}")
    except (local.LocalPipelineError, ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
