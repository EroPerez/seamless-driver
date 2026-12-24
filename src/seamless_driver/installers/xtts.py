#!/usr/bin/env python3
"""Instala XTTS v2 en un entorno privado; no modifica el perfil de voz."""
import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

from seamless_driver.paths import ROOT
import argparse
import subprocess
import sys
from pathlib import Path

REVISION = "6c2b0d75eae4b7047358e3b6bd9325f857d43f77"
FILES = ["config.json", "model.pth", "vocab.json", "speakers_xtts.pth",
         "LICENSE.txt", "README.md"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-dir", type=Path, default=ROOT)
    parser.add_argument("--python", default="python3.12")
    args = parser.parse_args()
    root = args.app_dir.expanduser().resolve()
    env = root / "venv-xtts"
    python = env / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not python.is_file():
        subprocess.run([args.python, "-m", "venv", str(env)], check=True)
    subprocess.run([
        str(python), "-m", "pip", "install", "--disable-pip-version-check",
        "--index-url", "https://download.pytorch.org/whl/cpu",
        "torch==2.9.1", "torchaudio==2.9.1", "torchcodec==0.8.1",
    ], check=True)
    subprocess.run([str(python), "-m", "pip", "install", "-r",
                    str(root / "requirements" / "xtts.txt")], check=True)
    subprocess.run([str(python), "-m", "pip", "check"], check=True)
    code = (
        "from huggingface_hub import snapshot_download;"
        f"snapshot_download('coqui/XTTS-v2',revision={REVISION!r},"
        f"allow_patterns={FILES!r},local_dir={str(root / 'models/xtts-v2')!r});"
        "from TTS.tts.models.xtts import Xtts;"
        "print('XTTS instalado. Selecciona una grabación propia en Ajustes.')"
    )
    subprocess.run([str(python), "-c", code], check=True)


if __name__ == "__main__":
    main()
