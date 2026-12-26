#!/usr/bin/env python3
"""Instala Seamless Driver en Windows o macOS dentro de esta misma carpeta.

    python src/seamless_driver/installers/portable.py [--languages spa,eng,fra] [--engines …]

En Linux usa ./install.sh.
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

import argparse
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import venv
from pathlib import Path

from seamless_driver.paths import PACKAGE, ROOT
from seamless_driver.engines.local import venv_python



# Rutas por variables de entorno: así no hay que escaparlas dentro del script.
WINDOWS_SHORTCUTS = """
$shell = New-Object -ComObject WScript.Shell
foreach ($folder in [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) {
  $link = $shell.CreateShortcut((Join-Path $folder 'Seamless Driver.lnk'))
  $link.TargetPath = $env:SD_LAUNCHER
  $link.WorkingDirectory = $env:SD_ROOT
  $link.IconLocation = $env:SD_ICON
  $link.WindowStyle = 7
  $link.Save()
}
"""


def windows_shortcuts(launcher: Path) -> None:
    """Accesos directos en el escritorio y el menú Inicio, con la consola minimizada."""
    env = dict(os.environ, SD_LAUNCHER=str(launcher), SD_ROOT=str(ROOT),
               SD_ICON=str(ROOT / "assets" / "seamless-driver.ico"))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", WINDOWS_SHORTCUTS],
                   env=env, check=True)


def mac_shortcuts(launcher: Path, home: Path) -> Path:
    """Crea la app en ~/Applications y un enlace en el escritorio."""
    bundle = home / "Applications" / "Seamless Driver.app"
    contents = bundle / "Contents"
    (contents / "MacOS").mkdir(parents=True, exist_ok=True)
    (contents / "Resources").mkdir(exist_ok=True)
    shutil.copyfile(ROOT / "assets" / "seamless-driver.icns", contents / "Resources" / "icon.icns")
    (contents / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": "Seamless Driver",
        "CFBundleIdentifier": "io.github.seamlessdriver.App",
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": "seamless-driver",
        "CFBundleIconFile": "icon.icns",
    }))
    # Se ejecuta en Terminal: allí macOS pide el micrófono y se detiene el servicio.
    script = contents / "MacOS" / "seamless-driver"
    script.write_text(f"#!/bin/sh\nexec open -a Terminal {shlex.quote(str(launcher))}\n",
                      encoding="utf-8")
    script.chmod(0o755)
    link = home / "Desktop" / bundle.name
    if link.is_symlink():
        link.unlink()
    if link.parent.is_dir() and not link.exists():
        link.symlink_to(bundle)
    return bundle


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-models", action="store_true", help="no descarga ni cambia los modelos")
    parser.add_argument("--languages", default="spa,eng", help="idiomas separados por comas (por defecto spa,eng)")
    parser.add_argument("--engines", help="motores separados por comas (por defecto todos)")
    parser.add_argument("--with-openvoice", action="store_true", help="instala también la clonación con OpenVoice V2")
    args = parser.parse_args()
    if sys.platform.startswith("linux"):
        parser.error("en Linux usa ./install.sh")
    if not (3, 11) <= sys.version_info[:2] <= (3, 13):
        parser.error("los motores locales necesitan Python 3.11, 3.12 o 3.13")
    env = ROOT / "venv"
    python = venv_python(env)
    if not python.is_file():
        venv.create(env, with_pip=True)
    command = [str(python), "-m", "pip", "install"]
    for name in ("requirements/portable.txt", "requirements/local.txt"):
        command += ["-r", str(ROOT / name)]
    subprocess.run(command, check=True)
    if not args.skip_models:
        command = [str(python), str(PACKAGE / "installers" / "models.py"),
                   "--dest", str(ROOT / "models"), "--languages", args.languages]
        if args.engines:
            command += ["--engines", args.engines]
        subprocess.run(command, check=True)
        if args.with_openvoice:
            subprocess.run([str(python), str(PACKAGE / "installers" / "openvoice.py"),
                            "--dest", str(ROOT / "models"), "--languages", args.languages], check=True)

    if os.name == "nt":
        launcher = ROOT / "seamless-driver.cmd"
        launcher.write_text(f'@"{python}" "{PACKAGE / "web" / "daemon.py"}" --open %*\r\n',
                            encoding="mbcs", newline="")
    else:
        launcher = ROOT / "seamless-driver.command"
        launcher.write_text(f'#!/bin/sh\nexec "{python}" "{PACKAGE / "web" / "daemon.py"}" --open "$@"\n',
                            encoding="utf-8")
        launcher.chmod(0o755)
    try:
        if os.name == "nt":
            windows_shortcuts(launcher)
        else:
            mac_shortcuts(launcher, Path.home())
        print("\nInstalado. Abre «Seamless Driver» con el icono del escritorio.")
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"\nInstalado, pero no se pudo crear el icono ({exc}). Abre: {launcher}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
