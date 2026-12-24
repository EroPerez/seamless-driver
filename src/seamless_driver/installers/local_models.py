#!/usr/bin/env python3
"""Instala los modelos del motor rápido local de Seamless Driver.

Perfil incluido (español ↔ inglés):

* faster-whisper ``whisper-base`` (int8) para reconocimiento de voz.
* Opus-MT ``es-en`` y ``en-es`` convertidos a CTranslate2 int8.
* Voces Piper ``es_ES-sharvard-medium`` y ``en_US-lessac-medium``.

Los archivos se pueden copiar de un directorio local ya verificado
(``--source``) o descargar de sus fuentes oficiales con revisión fija y
SHA-256. No se sobrescribe una instalación completa y válida.
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

from seamless_driver.paths import ROOT
import argparse
import hashlib
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

WHISPER_REPO = "Systran/faster-whisper-base"
WHISPER_REVISION = "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"
PIPER_REPO = "rhasspy/piper-voices"
PIPER_REVISION = "f91ed70ea42ea6cd64ed84e69e1d005dade0b9d7"
OPUS_MODELS = {
    "en-es": (
        "https://object.pouta.csc.fi/Tatoeba-MT-models/eng-spa/opus-2021-02-19.zip",
        "f76bd91280deb275a36ccee61c1069e7808badd3e19ac73f0def08f18aaf896d",
    ),
    "es-en": (
        "https://object.pouta.csc.fi/Tatoeba-MT-models/spa-eng/opus-2021-02-19.zip",
        "9e8424c19bc86992b7d723c23d07193933e7c53d67f551ae3471af6065cc64f6",
    ),
}
VOICES = (
    ("en", "en_US-lessac-medium", "en/en_US/lessac/medium"),
    ("es", "es_ES-sharvard-medium", "es/es_ES/sharvard/medium"),
)
WHISPER_FILES = (
    "README.md",
    "config.json",
    "model.bin",
    "tokenizer.json",
    "vocabulary.txt",
)

# Hashes SHA-256 de los archivos finales del perfil (los mismos que usa la
# instalación de referencia; permiten verificar copias locales).
EXPECTED_HASHES = {
    "whisper-base/README.md": "b922acef3616e27b1d416260b63ba7114c732f0315012006781af2da69cd1ebf",
    "whisper-base/config.json": "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a",
    "whisper-base/model.bin": "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
    "whisper-base/tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    "whisper-base/vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
    "en-es/LICENSE": "945fbcb37deca05bccd7c3ca0e261679f1f5373515504fdbad68f6f3cf6f49b9",
    "en-es/README.md": "0c2de3b69d0afd7cd6f59cc9910e2dfa4e114bdf9849e60b6e5b5f2fca17d282",
    "en-es/ct2/config.json": "ab8edb706893e227a5a6435f0938210f1e36ae0ebba94acd40720110865ab347",
    "en-es/ct2/model.bin": "551cefdb78804acbf62242fcdb58e7ecfd271ea906c561876d7706e41e2348ca",
    "en-es/ct2/shared_vocabulary.json": "040e48c9d00734f48506e052695837720bd1f6aa01c70636cde83038362baf19",
    "en-es/source.spm": "4dd547c24816a335e7b0b2e63376a8f1b3cbfc671eda5ab808dd44fdadaa8791",
    "en-es/target.spm": "e236ee6d866b635c0142114f8647f39831f9d92534aa2aad75c942f6a78ad0e3",
    "es-en/LICENSE": "945fbcb37deca05bccd7c3ca0e261679f1f5373515504fdbad68f6f3cf6f49b9",
    "es-en/README.md": "ea439e386dbf1d4a60ba9360f796674efa9e49389a1b63242601503ff964bc18",
    "es-en/ct2/config.json": "ab8edb706893e227a5a6435f0938210f1e36ae0ebba94acd40720110865ab347",
    "es-en/ct2/model.bin": "ffd1e8c8b6ae59edc0d28d472ca52a412eb81c9665ada494c53d4cb6c765fb74",
    "es-en/ct2/shared_vocabulary.json": "040e48c9d00734f48506e052695837720bd1f6aa01c70636cde83038362baf19",
    "es-en/source.spm": "e236ee6d866b635c0142114f8647f39831f9d92534aa2aad75c942f6a78ad0e3",
    "es-en/target.spm": "4dd547c24816a335e7b0b2e63376a8f1b3cbfc671eda5ab808dd44fdadaa8791",
    "en_US-lessac-medium.MODEL_CARD": "ce49eb457742208166d399a40cdec2c7fa9db77960930031564ab56f12882645",
    "en_US-lessac-medium.onnx": "5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f",
    "en_US-lessac-medium.onnx.json": "efe19c417bed055f2d69908248c6ba650fa135bc868b0e6abb3da181dab690a0",
    "es_ES-sharvard-medium.MODEL_CARD": "05d80690fb21967f301e69a86c61b3c2320002f941a0d7f9423c805ae653b59f",
    "es_ES-sharvard-medium.onnx": "234dc4cf0fdb53ccb76b9b2c4d7ef1330364762674c1b78c1b62d8608c528a54",
    "es_ES-sharvard-medium.onnx.json": "c3d92a576c2fb5ac5120c9feeb6dd09e6577a564e20c75b91981ee1ceb441a90",
}
REQUIRED_FILES = (
    "whisper-base/README.md",
    "whisper-base/config.json",
    "whisper-base/model.bin",
    "whisper-base/tokenizer.json",
    "whisper-base/vocabulary.txt",
    "en-es/LICENSE",
    "en-es/README.md",
    "en-es/ct2/config.json",
    "en-es/ct2/model.bin",
    "en-es/ct2/shared_vocabulary.json",
    "en-es/source.spm",
    "en-es/target.spm",
    "es-en/LICENSE",
    "es-en/README.md",
    "es-en/ct2/config.json",
    "es-en/ct2/model.bin",
    "es-en/ct2/shared_vocabulary.json",
    "es-en/source.spm",
    "es-en/target.spm",
    "en_US-lessac-medium.MODEL_CARD",
    "en_US-lessac-medium.onnx",
    "en_US-lessac-medium.onnx.json",
    "es_ES-sharvard-medium.MODEL_CARD",
    "es_ES-sharvard-medium.onnx",
    "es_ES-sharvard-medium.onnx.json",
)

MAX_ARCHIVE = 2 * 1024**3


class InstallError(RuntimeError):
    """Error de instalación con mensaje para el usuario."""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def tls_context() -> ssl.SSLContext:
    return ssl.create_default_context()


def default_destination() -> Path:
    local = ROOT / "models"
    # En ejecución normal el script está en ~/.local/share/seamless-driver.
    return local


def default_cache() -> Path:
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".cache"
    return base / "seamless-driver"


def _copy_from_source(source: Path, destination: Path) -> bool:
    if not source.is_dir():
        return False
    missing: list[str] = []
    mismatched: list[str] = []
    for relative in REQUIRED_FILES:
        candidate = source / relative
        if not candidate.is_file():
            missing.append(relative)
            continue
        expected = EXPECTED_HASHES.get(relative)
        if expected and sha256(candidate) != expected:
            mismatched.append(relative)
    if missing or mismatched:
        details: list[str] = []
        if missing:
            details.append(f"{len(missing)} archivos faltantes")
        if mismatched:
            details.append(f"{len(mismatched)} archivos con SHA-256 distinto")
        print(
            f"La copia local {source} no coincide con el perfil esperado ("
            + ", ".join(details)
            + "); se descargarán los modelos.",
            flush=True,
        )
        return False
    print(f"Copiando modelos rápidos locales desde {source}…", flush=True)
    for relative in REQUIRED_FILES:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / relative, target)
    return True


def _download_file(url: str, target: Path, expected: str, *, label: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    attempts = 3
    for attempt in range(1, attempts + 1):
        temporary = target.with_name(target.name + ".part")
        try:
            print(f"Descargando {label}…", flush=True)
            request = urllib.request.Request(
                url, headers={"User-Agent": "SeamlessDriver/2.0"}
            )
            digest = hashlib.sha256()
            size = 0
            last_reported = 0
            with urllib.request.urlopen(
                request, timeout=60, context=tls_context()
            ) as response, temporary.open("wb") as output:
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
                    if size - last_reported >= 16 * 1024 * 1024:
                        last_reported = size
                        print(
                            f"  {label}: {size // (1024 * 1024)} MiB",
                            flush=True,
                        )
            actual = digest.hexdigest()
            if actual != expected:
                temporary.unlink(missing_ok=True)
                raise InstallError(
                    f"SHA-256 incorrecto para {label}: {actual} != {expected}"
                )
            os.replace(temporary, target)
            return
        except InstallError:
            raise
        except (OSError, urllib.error.URLError) as exc:
            temporary.unlink(missing_ok=True)
            if attempt == attempts:
                raise InstallError(f"No se pudo descargar {label}: {exc}") from exc
            print(
                f"Aviso: fallo descargando {label} ({exc}); reintentando…",
                file=sys.stderr,
                flush=True,
            )
            time.sleep(attempt)
    raise InstallError(f"No se pudo descargar {label}")


def _download_archive(
    pair: str, url: str, expected: str, archive: Path
) -> Path:
    archive.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, 4):
        offset = archive.stat().st_size if archive.exists() else 0
        if offset and sha256(archive) == expected:
            return archive
        headers = {"User-Agent": "SeamlessDriver/2.0"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        request = urllib.request.Request(url, headers=headers)
        try:
            print(f"Descargando traducción {pair}…", flush=True)
            with urllib.request.urlopen(
                request, timeout=60, context=tls_context()
            ) as response:
                final = urllib.parse.urlparse(response.geturl())
                if final.scheme != "https" or final.hostname != "object.pouta.csc.fi":
                    raise InstallError("destino de descarga OPUS inesperado")
                resume = offset > 0 and getattr(response, "status", 200) == 206
                if resume and not response.headers.get(
                    "Content-Range", ""
                ).startswith(f"bytes {offset}-"):
                    raise InstallError("reanudación OPUS inválida")
                total = offset if resume else 0
                last_reported = 0
                with archive.open("ab" if resume else "wb") as output:
                    while chunk := response.read(1024 * 1024):
                        output.write(chunk)
                        total += len(chunk)
                        if total > MAX_ARCHIVE:
                            raise InstallError("archivo OPUS demasiado grande")
                        if total - last_reported >= 16 * 1024 * 1024:
                            last_reported = total
                            print(
                                f"  {pair}: {total // (1024 * 1024)} MiB",
                                flush=True,
                            )
            if sha256(archive) != expected:
                archive.unlink(missing_ok=True)
                raise InstallError(
                    f"SHA-256 incorrecto para el archivo OPUS {pair}"
                )
            return archive
        except InstallError:
            if attempt == 3:
                raise
        except (OSError, urllib.error.URLError) as exc:
            if attempt == 3:
                raise InstallError(
                    f"No se pudo descargar la traducción {pair}: {exc}"
                ) from exc
            print(
                f"Aviso: fallo descargando {pair} ({exc}); reintentando…",
                file=sys.stderr,
                flush=True,
            )
        time.sleep(attempt)
    raise InstallError(f"No se pudo descargar la traducción {pair}")


def _extract_opus(archive: Path, source_dir: Path) -> None:
    source_dir.mkdir(parents=True, exist_ok=True)
    total = 0
    with zipfile.ZipFile(archive) as bundle:
        for item in bundle.infolist():
            name = Path(item.filename).name
            if item.is_dir() or not (
                name == "LICENSE"
                or name.endswith(
                    (".npz", ".yml", ".yaml", ".spm", ".md", ".txt")
                )
            ):
                continue
            total += item.file_size
            if total > MAX_ARCHIVE:
                raise InstallError("contenido OPUS extraído demasiado grande")
            with bundle.open(item) as origin, (source_dir / name).open("wb") as target:
                shutil.copyfileobj(origin, target)
    for name in ("decoder.yml", "source.spm", "target.spm"):
        if not (source_dir / name).is_file():
            raise InstallError(f"el archivo OPUS no contiene {name}")


def _install_whisper(stage: Path) -> None:
    base = f"https://huggingface.co/{WHISPER_REPO}/resolve/{WHISPER_REVISION}"
    for filename in WHISPER_FILES:
        relative = f"whisper-base/{filename}"
        _download_file(
            f"{base}/{filename}?download=true",
            stage / relative,
            EXPECTED_HASHES[relative],
            label=relative,
        )


def _install_voices(stage: Path) -> None:
    for _lang, voice, remote_dir in VOICES:
        for suffix, remote_name in (
            (".onnx", f"{voice}.onnx"),
            (".onnx.json", f"{voice}.onnx.json"),
            (".MODEL_CARD", "MODEL_CARD"),
        ):
            relative = f"{voice}{suffix}"
            url = (
                f"https://huggingface.co/{PIPER_REPO}/resolve/"
                f"{PIPER_REVISION}/{remote_dir}/{remote_name}?download=true"
            )
            _download_file(
                url,
                stage / relative,
                EXPECTED_HASHES[relative],
                label=relative,
            )


def _install_opus_pair(stage: Path, pair: str, cache: Path) -> None:
    url, expected_archive = OPUS_MODELS[pair]
    archive = cache / f"{expected_archive}.part"
    _download_archive(pair, url, expected_archive, archive)
    with tempfile.TemporaryDirectory(prefix=f"opus-{pair}-") as temporary:
        source_dir = Path(temporary) / "source"
        _extract_opus(archive, source_dir)
        for name in ("source.spm", "target.spm", "LICENSE", "README.md"):
            extracted = source_dir / name
            relative = f"{pair}/{name}"
            if extracted.is_file() and relative in EXPECTED_HASHES:
                if sha256(extracted) != EXPECTED_HASHES[relative]:
                    raise InstallError(
                        f"el archivo {relative} extraído no coincide con su SHA-256"
                    )

        converter = Path(sys.executable).with_name(
            "ct2-opus-mt-converter.exe" if os.name == "nt" else "ct2-opus-mt-converter"
        )
        if not converter.is_file():
            raise InstallError(
                "no se encontró ct2-opus-mt-converter; "
                "instala las dependencias de requirements/local.txt"
            )
        target = stage / pair
        target.mkdir(parents=True, exist_ok=True)
        print(f"Convirtiendo traducción {pair} a CTranslate2 INT8…", flush=True)
        subprocess.run(
            [
                str(converter),
                "--model_dir",
                str(source_dir),
                "--output_dir",
                str(target / "ct2"),
                "--quantization",
                "int8",
            ],
            check=True,
            timeout=600,
        )
        for name in ("source.spm", "target.spm", "LICENSE", "README.md"):
            source_file = source_dir / name
            if source_file.is_file():
                shutil.copyfile(source_file, target / name)
    archive.unlink(missing_ok=True)
    for required in (
        "ct2/model.bin",
        "ct2/config.json",
        "ct2/shared_vocabulary.json",
        "source.spm",
        "target.spm",
    ):
        if not (stage / pair / required).is_file():
            raise InstallError(f"la conversión de {pair} no generó {required}")


def _write_manifest(stage: Path, source_description: str) -> None:
    files = {}
    for relative in REQUIRED_FILES:
        path = stage / relative
        if not path.is_file():
            raise InstallError(f"falta el archivo instalado {relative}")
        files[relative] = {"sha256": sha256(path), "size": path.stat().st_size}
    manifest = {
        "format": 1,
        "profile": "fast-es-en",
        "source": source_description,
        "components": {
            "asr": "Systran/faster-whisper-base@"
            + WHISPER_REVISION
            + " (CTranslate2 int8)",
            "translation": "Helsinki-NLP Opus-MT es↔en 2021-02-19 (CTranslate2 int8)",
            "tts": "rhasspy/piper-voices@"
            + PIPER_REVISION
            + " (es_ES-sharvard-medium, en_US-lessac-medium)",
        },
        "files": files,
    }
    (stage / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def verify_installed(destination: Path) -> tuple[bool, str]:
    manifest_path = destination / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            files = manifest.get("files") or {}
            for relative in REQUIRED_FILES:
                entry = files.get(relative)
                path = destination / relative
                if not isinstance(entry, dict) or not path.is_file():
                    return False, f"falta {relative}"
                if sha256(path) != entry.get("sha256"):
                    return False, f"{relative} no coincide con el manifiesto"
            return True, "modelos locales verificados"
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return False, f"manifiesto inválido: {exc}"
    for relative in REQUIRED_FILES:
        path = destination / relative
        if not path.is_file():
            return False, f"falta {relative}"
        expected = EXPECTED_HASHES.get(relative)
        if expected and sha256(path) != expected:
            return False, f"{relative} no coincide con el SHA-256 esperado"
    return True, "modelos locales presentes"


def _publish(stage: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    backup: Path | None = None
    if destination.exists():
        backup = destination.with_name(
            f".{destination.name}.old-{os.getpid()}-{int(time.time())}"
        )
        destination.rename(backup)
    try:
        stage.rename(destination)
    except BaseException:
        if backup is not None and backup.exists() and not destination.exists():
            backup.rename(destination)
        raise
    if backup is not None:
        shutil.rmtree(backup, ignore_errors=True)


def install(
    destination: Path,
    *,
    source: Path | None = None,
    cache: Path | None = None,
) -> int:
    destination = destination.expanduser().resolve()
    valid, reason = verify_installed(destination)
    if valid:
        print(f"Modelos rápidos locales ya instalados en {destination} ({reason}).")
        return 0
    if destination.exists():
        print(f"Instalación local incompleta ({reason}); se reparará.", flush=True)

    cache = (cache or default_cache()).expanduser().resolve()
    cache.mkdir(parents=True, exist_ok=True)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".models-stage-", dir=str(destination.parent)
    ) as temporary:
        stage = Path(temporary)
        source_description = "descarga oficial verificada"
        copied = False
        if source is not None:
            copied = _copy_from_source(source.expanduser().resolve(), stage)
            if copied:
                source_description = f"copia local verificada: {source.expanduser().resolve()}"
        if not copied:
            _install_whisper(stage)
            _install_opus_pair(stage, "en-es", cache)
            _install_opus_pair(stage, "es-en", cache)
            _install_voices(stage)
        _write_manifest(stage, source_description)
        valid, reason = verify_installed(stage)
        if not valid:
            raise InstallError(f"la instalación quedó incompleta: {reason}")
        _publish(stage, destination)
    print(f"Modelos rápidos locales instalados en {destination}.", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Instala los modelos rápidos locales (Whisper + Opus-MT + Piper)"
    )
    parser.add_argument(
        "--dest",
        default=str(default_destination()),
        help="directorio de destino (por defecto models/ junto al código)",
    )
    parser.add_argument(
        "--source",
        help="directorio de modelos locales ya verificados (evita la descarga)",
    )
    parser.add_argument(
        "--cache",
        default=str(default_cache()),
        help="caché para descargas grandes (por defecto ~/.cache/seamless-driver)",
    )
    args = parser.parse_args(argv)
    try:
        return install(
            Path(args.dest),
            source=Path(args.source) if args.source else None,
            cache=Path(args.cache),
        )
    except (InstallError, OSError, subprocess.SubprocessError) as exc:
        print(f"Error instalando modelos rápidos locales: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
