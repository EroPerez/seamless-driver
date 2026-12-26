#!/usr/bin/env python3
"""Descarga los modelos locales. Es el único momento en que se usa Internet.

    models.py --languages spa,eng,fra --engines parakeet,opus,argos,piper

Los archivos tienen revisión y SHA-256 fijos (``engines/models.json``). Lo que
ya está instalado y es correcto no se vuelve a descargar. Con ``--source`` se
copian de otra carpeta ``models`` en vez de descargarlos.
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from seamless_driver.engines import catalog, polish
from seamless_driver.paths import ROOT

ENGINES = [engine for layer in catalog.ENGINES.values() for engine in layer
           if engine not in catalog.EXTERNAL] + [polish.MODEL]
NEUTTS_PAGE = "https://huggingface.co/neuphonic/neutts-mini-1"
MAX_ARCHIVE = 2 * 1024**3


class InstallError(RuntimeError):
    """Error de instalación con mensaje para el usuario."""


class AccessError(InstallError):
    """El modelo exige aceptar sus condiciones en Hugging Face."""


def sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def default_cache() -> Path:
    base = os.environ.get("XDG_CACHE_HOME")
    return (Path(base).expanduser() if base else Path.home() / ".cache") / "seamless-driver"


def hugging_face_token() -> str:
    token = os.environ.get("HF_TOKEN", "").strip()
    if token:
        return token
    home = Path(os.environ.get("HF_HOME", "~/.cache/huggingface")).expanduser()
    try:
        return (home / "token").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _request(url: str, offset: int) -> urllib.request.Request:
    request = urllib.request.Request(url, headers={"User-Agent": "SeamlessDriver/3.0"})
    if offset:
        request.add_header("Range", f"bytes={offset}-")
    token = hugging_face_token()
    if token and urllib.parse.urlparse(url).hostname == "huggingface.co":
        # Sin redirigir: la clave no debe llegar al servidor de descargas.
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    return request


def download(urls: list[str], expected: str, cache: Path, label: str) -> Path:
    """Descarga a la caché (reanudando si quedó a medias) y comprueba el SHA-256."""
    cache.mkdir(parents=True, exist_ok=True)
    partial = cache / f"{expected}.part"
    failure = "sin fuentes"
    for url in urls:
        for attempt in range(1, 4):
            offset = partial.stat().st_size if partial.exists() else 0
            if offset and sha256(partial) == expected:
                return partial
            try:
                with urllib.request.urlopen(_request(url, offset), timeout=60) as response:
                    resumed = offset > 0 and response.status == 206
                    size = offset if resumed else 0
                    reported = size
                    print(f"Descargando {label}…", flush=True)
                    with partial.open("ab" if resumed else "wb") as output:
                        while chunk := response.read(1024 * 1024):
                            output.write(chunk)
                            size += len(chunk)
                            if size - reported >= 100 * 1024 * 1024:
                                reported = size
                                print(f"  {size // (1024 * 1024)} MiB", flush=True)
                if sha256(partial) == expected:
                    return partial
                failure = "el SHA-256 no coincide"
                partial.unlink()
                break  # el archivo de esta fuente es otro: probar la siguiente
            except urllib.error.HTTPError as exc:
                exc.close()
                failure = f"HTTP {exc.code}"
                if exc.code in (401, 403) and "neuphonic/" in url:
                    raise AccessError(label) from exc
                if exc.code == 416:
                    partial.unlink(missing_ok=True)
                elif exc.code < 500:
                    break
            except OSError as exc:
                failure = str(exc)
            if attempt < 3:
                time.sleep(attempt)
    raise InstallError(f"no se pudo descargar {label}: {failure}")


def _place(origin: Path, target: Path) -> None:
    """Deja el archivo en su sitio de una vez: nunca queda uno a medias."""
    target.parent.mkdir(parents=True, exist_ok=True)
    draft = target.with_name(target.name + ".new")
    shutil.copyfile(origin, draft)
    os.replace(draft, target)


def _install_file(item: dict, destination: Path, source: Path | None, cache: Path) -> None:
    target = destination / item["path"]
    if target.is_file() and sha256(target) == item["sha256"]:
        return
    if source is not None:
        origin = source / item["path"]
        if origin.is_file() and sha256(origin) == item["sha256"]:
            _place(origin, target)
            return
    archive = download([item["url"]], item["sha256"], cache, item["path"])
    _place(archive, target)
    archive.unlink()


def _argos_ready(folder: Path, digest: str) -> bool:
    try:
        record = json.loads((folder / "installed.json").read_text(encoding="utf-8"))
        return record["archive"] == digest and all(
            (folder / name).stat().st_size == size for name, size in record["files"].items())
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _install_argos(name: str, archive: dict, destination: Path, source: Path | None, cache: Path) -> None:
    folder = destination / name
    if _argos_ready(folder, archive["sha256"]):
        return
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".argos-") as temporary:
        stage = Path(temporary) / "package"
        if source is not None and _argos_ready(source / name, archive["sha256"]):
            shutil.copytree(source / name, stage)
        else:
            package = download(archive["urls"], archive["sha256"], cache, name)
            files: dict[str, int] = {}
            with zipfile.ZipFile(package) as bundle:
                if sum(item.file_size for item in bundle.infolist()) > MAX_ARCHIVE:
                    raise InstallError(f"{name} ocupa demasiado")
                for item in bundle.infolist():
                    # Carpeta del paquete / archivo, o carpeta / model / archivo.
                    parts = item.filename.split("/")[1:]
                    if item.is_dir() or ".." in parts or not (
                            len(parts) == 1 or (len(parts) == 2 and parts[0] == "model")):
                        continue
                    target = stage.joinpath(*parts)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(item) as origin, target.open("wb") as output:
                        shutil.copyfileobj(origin, output)
                    files["/".join(parts)] = item.file_size
            (stage / "installed.json").write_text(
                json.dumps({"archive": archive["sha256"], "files": files}, indent=1), encoding="utf-8")
            package.unlink()
        shutil.rmtree(folder, ignore_errors=True)
        os.replace(stage, folder)


def _install_opus(name: str, component: dict, destination: Path, source: Path | None, cache: Path) -> None:
    """Opus-MT se publica para Marian: se convierte a CTranslate2 en este equipo."""
    pair = name.removeprefix("opus/")
    for root in (destination, source):
        if root is not None and all(
                (root / item["path"]).is_file() and sha256(root / item["path"]) == item["sha256"]
                for item in component["files"]):
            if root is source:
                for item in component["files"]:
                    _place(root / item["path"], destination / item["path"])
            return
    package = download(component["convert"]["urls"], component["convert"]["sha256"], cache, name)
    converter = Path(sys.executable).with_name(
        "ct2-opus-mt-converter.exe" if os.name == "nt" else "ct2-opus-mt-converter")
    if not converter.is_file():
        raise InstallError("falta ct2-opus-mt-converter; instala requirements/local.txt")
    with tempfile.TemporaryDirectory(prefix="opus-") as temporary:
        marian, stage = Path(temporary) / "marian", Path(temporary) / pair
        marian.mkdir()
        with zipfile.ZipFile(package) as bundle:
            if sum(item.file_size for item in bundle.infolist()) > MAX_ARCHIVE:
                raise InstallError(f"{name} ocupa demasiado")
            for item in bundle.infolist():
                if not item.is_dir():
                    with bundle.open(item) as origin, (marian / Path(item.filename).name).open("wb") as output:
                        shutil.copyfileobj(origin, output)
        print(f"Convirtiendo {name}…", flush=True)
        subprocess.run([str(converter), "--model_dir", str(marian), "--output_dir", str(stage / "ct2"),
                        "--quantization", "int8"], check=True, timeout=600)
        for file in ("source.spm", "target.spm", "LICENSE", "README.md"):
            shutil.copyfile(marian / file, stage / file)
        for item in component["files"]:
            if sha256(stage.parent / item["path"]) != item["sha256"]:
                raise InstallError(f"{item['path']} no coincide con el SHA-256 esperado")
            _place(stage.parent / item["path"], destination / item["path"])
    package.unlink()


def selection(languages: list[str], engines: list[str]) -> list[str]:
    """Modelos necesarios para esos idiomas (todos entre sí) y esos motores."""
    shorts = [catalog.short_code(code) for code in languages]
    names: dict[str, None] = {}
    for layer, options in catalog.ENGINES.items():
        for engine in options:
            if engine not in engines:
                continue
            for a in shorts:
                for b in shorts:
                    if a != b or layer != "mt":
                        names.update(dict.fromkeys(catalog.needed(layer, engine, a, b) or ()))
    if polish.MODEL in engines and polish.LANGUAGES.intersection(shorts):
        names[polish.MODEL] = None
    return list(names)


def install(names: list[str], destination: Path, *, source: Path | None = None, cache: Path | None = None) -> list[str]:
    """Instala los modelos y devuelve los que no se pudieron obtener por permisos."""
    cache = cache or default_cache()
    denied = []
    for number, name in enumerate(names, 1):
        component = catalog.components()[name]
        print(f"[{number}/{len(names)}] {name}", flush=True)
        try:
            if "archive" in component:
                _install_argos(name, component["archive"], destination, source, cache)
            elif "convert" in component:
                _install_opus(name, component, destination, source, cache)
            else:
                for item in component["files"]:
                    _install_file(item, destination, source, cache)
        except AccessError:
            denied.append(name)
    return denied


def _choices(value: str, valid: list[str], what: str) -> list[str]:
    items = [item.strip().lower() for item in value.split(",") if item.strip()]
    unknown = [item for item in items if item not in valid]
    if unknown or not items:
        raise argparse.ArgumentTypeError(f"{what}: {', '.join(unknown) or 'vacío'}. Opciones: {', '.join(valid)}")
    return items


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Descarga los modelos locales de Seamless Driver")
    parser.add_argument("--dest", type=Path, default=ROOT / "models", help="carpeta de modelos")
    parser.add_argument("--source", type=Path, help="otra carpeta de modelos de la que copiar")
    parser.add_argument("--cache", type=Path, default=default_cache(), help="descargas a medias")
    parser.add_argument(
        "--languages", default=["spa", "eng"],
        type=lambda value: [catalog.language_code(code) for code in _choices(
            value, [*catalog.LANGUAGE_INFO, *(info.short for info in catalog.LANGUAGE_INFO.values())], "idioma no admitido")],
        help="códigos separados por comas (por defecto spa,eng)")
    parser.add_argument(
        "--engines", default=ENGINES, type=lambda value: _choices(value, ENGINES, "motor desconocido"),
        help=f"motores separados por comas (por defecto todos: {','.join(ENGINES)})")
    args = parser.parse_args(argv)
    try:
        denied = install(selection(args.languages, args.engines), args.dest, source=args.source, cache=args.cache)
    except (InstallError, OSError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        print(f"Error instalando los modelos: {exc}", file=sys.stderr)
        return 1
    if denied:
        print(
            "\nNeuTTS Mini no se ha instalado: necesita tu permiso en Hugging Face.\n"
            f"  1. Entra en {NEUTTS_PAGE} y acepta las condiciones.\n"
            "  2. Crea una clave de lectura en https://huggingface.co/settings/tokens\n"
            "  3. Repite la instalación con HF_TOKEN=tu_clave delante de la orden.\n"
            "El resto funciona sin ella.", file=sys.stderr)
    ready = catalog.ready_languages(catalog.installed(args.dest))
    print("Idiomas listos: " + (", ".join(catalog.LANGUAGE_INFO[code].name for code in ready) or "ninguno"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
