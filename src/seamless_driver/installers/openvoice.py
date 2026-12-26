#!/usr/bin/env python3
"""Instala la clonación de voz con OpenVoice V2, que es opcional.

    python src/seamless_driver/installers/openvoice.py --languages spa,eng

Crea ``venv-openvoice/`` junto a ``venv/`` y descarga los modelos de los idiomas
que OpenVoice admite. Lo llaman ``install.sh --with-openvoice`` y ``portable.py``.
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

import argparse
import subprocess
import sys
import venv
import zipfile
from pathlib import Path

from seamless_driver.engines import catalog
from seamless_driver.engines.local import venv_python
from seamless_driver.engines.openvoice import LANGUAGES
from seamless_driver.installers import models
from seamless_driver.paths import ROOT


def environment(env: Path, codes: list[str]) -> None:
    python = venv_python(env)
    if not python.is_file():
        venv.create(env, with_pip=True)
    pip = [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-input"]
    requirements = ROOT / "requirements"
    subprocess.run([*pip, "-r", str(requirements / "openvoice.txt")], check=True)
    subprocess.run([*pip, "--no-deps", "-r", str(requirements / "openvoice-source.txt")], check=True)
    if "ja" in codes:
        # El diccionario completo solo lo usa el japonés; para el resto basta unidic-lite.
        subprocess.run([*pip, "unidic==1.1.0"], check=True)
        subprocess.run([str(python), "-m", "unidic", "download"], check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Instala la clonación de voz con OpenVoice V2")
    parser.add_argument("--dest", type=Path, default=ROOT / "models", help="carpeta de modelos")
    parser.add_argument("--source", type=Path, help="otra carpeta de modelos de la que copiar")
    parser.add_argument("--languages", default="spa,eng", help="idiomas separados por comas (por defecto spa,eng)")
    args = parser.parse_args(argv)
    codes = [code for code in dict.fromkeys(map(catalog.short_code, args.languages.split(","))) if code in LANGUAGES]
    if not codes:
        parser.error(f"OpenVoice solo admite: {', '.join(LANGUAGES)}")
    try:
        environment(ROOT / "venv-openvoice", codes)
        models.install(["openvoice", *(f"openvoice/{code}" for code in codes)], args.dest, source=args.source)
    except (models.InstallError, OSError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        print(f"Error instalando OpenVoice: {exc}", file=sys.stderr)
        return 1
    print("OpenVoice listo para: " + ", ".join(catalog.LANGUAGE_INFO[catalog.language_code(code)].name for code in codes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
