#!/usr/bin/env python3
"""Driver mínimo para la API SeamlessM4T (texto y audio).

Expone la configuración persistente del puente y un cliente sin dependencias
externas para los endpoints:

  POST /v1/translate              T2TT (texto -> texto)
  POST /v1/responses              T2TT con formato OpenAI Responses
  POST /v1/audio/transcriptions   ASR / S2TT
  POST /v1/audio/speech           T2ST (texto -> voz)
  POST /v1/audio/translations     S2ST (voz -> voz traducida)

También se puede usar desde la línea de comandos:

  python3 seamless_driver.py health
  python3 seamless_driver.py translate "Hola" --from spa --to eng
  python3 seamless_driver.py s2st entrada.wav --from spa --to eng -o salida.wav
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import local_pipeline

DEFAULT_BASE_URL = os.environ.get("SEAMLESS_M4T_URL", "http://127.0.0.1:8081")
CONFIG_ENV = "SEAMLESS_DRIVER_CONFIG"

# Códigos y nombres en inglés que entiende /v1/responses en "instructions".
LANGUAGES: dict[str, str] = {
    "afr": "Afrikaans",
    "amh": "Amharic",
    "ara": "Arabic",
    "arb": "Arabic",
    "asm": "Assamese",
    "azj": "Azerbaijani",
    "bel": "Belarusian",
    "ben": "Bengali",
    "bos": "Bosnian",
    "bul": "Bulgarian",
    "cat": "Catalan",
    "ces": "Czech",
    "ckb": "Central Kurdish",
    "cmn": "Mandarin Chinese",
    "cym": "Welsh",
    "dan": "Danish",
    "deu": "German",
    "ell": "Greek",
    "eng": "English",
    "est": "Estonian",
    "eus": "Basque",
    "fin": "Finnish",
    "fra": "French",
    "glg": "Galician",
    "guj": "Gujarati",
    "hau": "Hausa",
    "heb": "Hebrew",
    "hin": "Hindi",
    "hrv": "Croatian",
    "hun": "Hungarian",
    "hye": "Armenian",
    "ibo": "Igbo",
    "ind": "Indonesian",
    "isl": "Icelandic",
    "ita": "Italian",
    "jav": "Javanese",
    "jpn": "Japanese",
    "kan": "Kannada",
    "kat": "Georgian",
    "kaz": "Kazakh",
    "khm": "Khmer",
    "kir": "Kyrgyz",
    "kor": "Korean",
    "lao": "Lao",
    "lin": "Lingala",
    "lit": "Lithuanian",
    "lvs": "Latvian",
    "mal": "Malayalam",
    "mar": "Marathi",
    "mkd": "Macedonian",
    "mlt": "Maltese",
    "mri": "Maori",
    "mya": "Burmese",
    "nld": "Dutch",
    "npi": "Nepali",
    "nor": "Norwegian",
    "nya": "Nyanja",
    "oci": "Occitan",
    "ory": "Odia",
    "pcm": "Nigerian Pidgin",
    "pes": "Persian",
    "plt": "Plateau Malagasy",
    "pol": "Polish",
    "por": "Portuguese",
    "pus": "Pashto",
    "ron": "Romanian",
    "rus": "Russian",
    "slk": "Slovak",
    "slv": "Slovenian",
    "sna": "Shona",
    "snd": "Sindhi",
    "som": "Somali",
    "spa": "Spanish",
    "srp": "Serbian",
    "sun": "Sundanese",
    "swh": "Swahili",
    "swe": "Swedish",
    "tam": "Tamil",
    "tel": "Telugu",
    "tgk": "Tajik",
    "tgl": "Tagalog",
    "tha": "Thai",
    "tur": "Turkish",
    "ukr": "Ukrainian",
    "urd": "Urdu",
    "uzn": "Uzbek",
    "vie": "Vietnamese",
    "wol": "Wolof",
    "xho": "Xhosa",
    "yor": "Yoruba",
    "zul": "Zulu",
}

DEFAULT_CONFIG: dict[str, Any] = {
    "base_url": DEFAULT_BASE_URL,
    "api_key": "",
    "language_a": "spa",
    "language_b": "eng",
    "speaker_a": 0,
    "speaker_b": 1,
    "pipeline": "local",
    "fallback": True,
    "subtitles": True,
    "timeout_s": 120,
    "vad_threshold": 0.018,
    "remote_vad_threshold": 0.012,
    "physical_mic": "",
    "physical_output": "",
    "silence_ms": 700,
    "streaming": True,
    "stream_chunk_ms": 4000,
    "stream_silence_ms": 400,
    "voice_clone": False,
    "voice_reference": "",
    "min_utterance_ms": 350,
    "max_utterance_ms": 12000,
    "auto_turn": True,
    "input_device": "",
    "output_device": "",
}

_PIPELINES = {"local", "s2st", "cascade"}
_LANG_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{1,11}$")


class SeamlessError(RuntimeError):
    """Error devuelto por la API o por la conexión con ella."""

    def __init__(self, message: str, *, status: int | None = None, detail: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail


@dataclass
class TurnResult:
    """Resultado de un turno de conversación (rápido local, S2ST o cascada)."""

    audio: bytes
    audio_mime: str = "audio/wav"
    source_text: str = ""
    translated_text: str = ""
    pipeline: str = "local"
    latency_ms: int = 0
    warnings: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ configuración


def config_path() -> Path:
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "~/.config")
    return Path(xdg).expanduser() / "seamless-driver" / "config.json"


def _clean_base_url(value: Any) -> str:
    url = str(value).strip().rstrip("/")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("base_url debe ser una URL http(s) válida, por ejemplo http://127.0.0.1:8081")
    return url


def _clean_lang(value: Any, field_name: str) -> str:
    lang = str(value).strip().lower()
    if not _LANG_RE.match(lang):
        raise ValueError(f"{field_name} debe ser un código de idioma como spa o eng")
    return lang


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "si", "sí", "on", "yes"):
            return True
        if lowered in ("0", "false", "no", "off", ""):
            return False
    raise ValueError("valor booleano inválido")


def _as_int(value: Any, name: str, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} debe ser un entero") from exc
    if not low <= number <= high:
        raise ValueError(f"{name} debe estar entre {low} y {high}")
    return number


def _as_float(value: Any, name: str, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} debe ser un número") from exc
    if not low <= number <= high:
        raise ValueError(f"{name} debe estar entre {low} y {high}")
    return round(number, 4)


def validate_config(raw: dict[str, Any]) -> dict[str, Any]:
    """Valida y normaliza una configuración completa (o parcial sobre defaults)."""
    merged = dict(DEFAULT_CONFIG)
    merged.update({k: v for k, v in raw.items() if k in DEFAULT_CONFIG})

    clean: dict[str, Any] = {
        "base_url": _clean_base_url(merged["base_url"]),
        "api_key": str(merged.get("api_key") or "").strip(),
        "language_a": _clean_lang(merged["language_a"], "language_a"),
        "language_b": _clean_lang(merged["language_b"], "language_b"),
        "speaker_a": _as_int(merged["speaker_a"], "speaker_a", 0, 199),
        "speaker_b": _as_int(merged["speaker_b"], "speaker_b", 0, 199),
        "pipeline": str(merged["pipeline"]).strip().lower(),
        "fallback": _as_bool(merged["fallback"]),
        "subtitles": _as_bool(merged["subtitles"]),
        "timeout_s": _as_int(merged["timeout_s"], "timeout_s", 5, 600),
        "vad_threshold": _as_float(merged["vad_threshold"], "vad_threshold", 0.001, 0.5),
        "remote_vad_threshold": _as_float(
            merged["remote_vad_threshold"], "remote_vad_threshold", 0.001, 0.5
        ),
        "physical_mic": str(merged.get("physical_mic") or "").strip(),
        "physical_output": str(merged.get("physical_output") or "").strip(),
        "silence_ms": _as_int(merged["silence_ms"], "silence_ms", 200, 5000),
        "streaming": _as_bool(merged["streaming"]),
        "stream_chunk_ms": _as_int(merged["stream_chunk_ms"], "stream_chunk_ms", 1500, 10000),
        "stream_silence_ms": _as_int(merged["stream_silence_ms"], "stream_silence_ms", 200, 1000),
        "voice_clone": _as_bool(merged["voice_clone"]),
        "voice_reference": str(merged.get("voice_reference") or "").strip(),
        "min_utterance_ms": _as_int(merged["min_utterance_ms"], "min_utterance_ms", 100, 3000),
        "max_utterance_ms": _as_int(merged["max_utterance_ms"], "max_utterance_ms", 1000, 30000),
        "auto_turn": _as_bool(merged["auto_turn"]),
        "input_device": str(merged.get("input_device") or ""),
        "output_device": str(merged.get("output_device") or ""),
    }
    if clean["pipeline"] not in _PIPELINES:
        raise ValueError("pipeline debe ser 'local', 's2st' o 'cascade'")
    if clean["min_utterance_ms"] > clean["max_utterance_ms"]:
        raise ValueError("min_utterance_ms no puede superar max_utterance_ms")
    return clean


class ConfigStore:
    """Lee y guarda config.json de forma atómica."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config_path()
        self._config = self.load()

    def load(self) -> dict[str, Any]:
        raw: dict[str, Any] = {}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw = loaded
            except (OSError, json.JSONDecodeError):
                raw = {}
        try:
            return validate_config(raw)
        except ValueError:
            return validate_config({})

    def get(self) -> dict[str, Any]:
        return dict(self._config)

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ValueError("la configuración debe ser un objeto JSON")
        unknown = sorted(set(patch) - set(DEFAULT_CONFIG))
        if unknown:
            raise ValueError(f"claves desconocidas: {', '.join(unknown)}")
        merged = dict(self._config)
        merged.update(patch)
        clean = validate_config(merged)
        self._save(clean)
        self._config = clean
        return self.get()

    def _save(self, config: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=".seamless-config-", suffix=".json"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(config, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


# ------------------------------------------------------------------ driver HTTP


def _filename_safe(filename: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename or "audio.wav").name)
    return base or "audio.wav"


def _content_type(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    return {
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".ogg": "audio/ogg",
        ".oga": "audio/ogg",
        ".opus": "audio/ogg",
        ".flac": "audio/flac",
        ".webm": "audio/webm",
    }.get(suffix, "application/octet-stream")


def _decode_error_body(raw: bytes) -> tuple[str, Any]:
    text = raw.decode("utf-8", errors="replace").strip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return text[:500] or "sin detalle", None
    detail: Any = payload
    if isinstance(payload, dict):
        for key in ("detail", "error", "message"):
            if key in payload:
                detail = payload[key]
                break
    if isinstance(detail, str):
        return detail[:800], detail
    return json.dumps(detail, ensure_ascii=False)[:800], detail


class SeamlessDriver:
    """Cliente de la API SeamlessM4T con soporte T2TT, ASR, TTS y S2ST."""

    def __init__(self, base_url: str = DEFAULT_BASE_URL, *, api_key: str = "",
                 timeout: float = 120.0) -> None:
        url = _clean_base_url(base_url)
        self.base_url = url
        self.api_key = api_key.strip()
        self.timeout = float(timeout)

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> "SeamlessDriver":
        return cls(
            config.get("base_url", DEFAULT_BASE_URL),
            api_key=str(config.get("api_key") or ""),
            timeout=float(config.get("timeout_s", 120)),
        )

    # -- infraestructura HTTP -------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> tuple[bytes, dict[str, str], int]:
        url = f"{self.base_url}{path}"
        request_headers = {"Accept": "*/*"}
        if self.api_key:
            request_headers["Authorization"] = f"Bearer {self.api_key}"
        if headers:
            request_headers.update(headers)
        request = urllib.request.Request(url, data=body, headers=request_headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                raw = response.read()
                return raw, {k.lower(): v for k, v in response.headers.items()}, response.status
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read()
                code = exc.code
            finally:
                exc.close()
            detail_text, detail_obj = _decode_error_body(raw)
            raise SeamlessError(
                f"SeamlessM4T respondió {code}: {detail_text}",
                status=code,
                detail=detail_obj,
            ) from exc
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise SeamlessError(f"No se pudo conectar con {self.base_url}: {reason}") from exc

    def _json(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        body = None
        headers: dict[str, str] = {"Accept": "application/json"}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        raw, _headers, _status = self._request(method, path, body=body, headers=headers, timeout=timeout)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            snippet = raw[:200].decode("utf-8", errors="replace")
            raise SeamlessError(f"Respuesta JSON inválida de {path}: {snippet}") from exc
        if not isinstance(data, dict):
            raise SeamlessError(f"Respuesta inesperada de {path}")
        return data

    @staticmethod
    def _multipart(
        fields: Iterable[tuple[str, str]],
        *,
        filename: str,
        audio: bytes,
    ) -> tuple[bytes, str]:
        boundary = "----SeamlessDriver" + secrets.token_hex(12)
        chunks: list[bytes] = []
        for name, value in fields:
            chunks.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                    f"{value}\r\n"
                ).encode("utf-8")
            )
        safe_name = _filename_safe(filename)
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
                f"Content-Type: {_content_type(safe_name)}\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(audio)
        chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
        return b"".join(chunks), f"multipart/form-data; boundary={boundary}"

    @staticmethod
    def _expect_audio(raw: bytes, headers: dict[str, str], path: str) -> bytes:
        content_type = headers.get("content-type", "").lower()
        if not raw:
            raise SeamlessError(f"{path} devolvió un audio vacío")
        if content_type.startswith("application/json") or raw[:1] == b"{":
            detail_text, detail_obj = _decode_error_body(raw)
            raise SeamlessError(f"{path} devolvió JSON en vez de audio: {detail_text}", detail=detail_obj)
        return raw

    # -- endpoints ------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        return self._json("GET", "/health")

    def models(self) -> dict[str, Any]:
        return self._json("GET", "/v1/models")

    def translate_text(self, text: str, source_lang: str, target_lang: str) -> str:
        if not text.strip():
            raise ValueError("el texto a traducir está vacío")
        data = self._json(
            "POST",
            "/v1/translate",
            payload={
                "text": text,
                "source_lang": _clean_lang(source_lang, "source_lang"),
                "target_lang": _clean_lang(target_lang, "target_lang"),
            },
        )
        translated = data.get("translated_text")
        if not isinstance(translated, str):
            translated = data.get("translation") or data.get("text")
        if not isinstance(translated, str):
            raise SeamlessError("La respuesta de /v1/translate no contiene translated_text")
        return translated.strip()

    def translate_responses(self, text: str, source_lang: str, target_lang: str) -> str:
        if not text.strip():
            raise ValueError("el texto a traducir está vacío")
        src = _clean_lang(source_lang, "source_lang")
        tgt = _clean_lang(target_lang, "target_lang")
        instruction = (
            f"Translate from {LANGUAGES.get(src, src)} to {LANGUAGES.get(tgt, tgt)}. "
            "Return only the translated text."
        )
        data = self._json(
            "POST",
            "/v1/responses",
            payload={
                "model": "seamless-m4t",
                "input": text,
                "instructions": instruction,
            },
        )
        texts: list[str] = []
        output = data.get("output")
        if isinstance(output, list):
            for item in output:
                if not isinstance(item, dict):
                    continue
                content = item.get("content")
                if not isinstance(content, list):
                    continue
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        texts.append(part["text"])
        if not texts and isinstance(data.get("output_text"), str):
            texts.append(data["output_text"])
        if not texts:
            raise SeamlessError("La respuesta de /v1/responses no contiene output_text")
        return "\n".join(texts).strip()

    def transcribe(
        self,
        audio: bytes,
        *,
        language: str = "eng",
        filename: str = "audio.wav",
        response_format: str = "json",
        temperature: float = 0.0,
    ) -> str:
        if not audio:
            raise ValueError("el audio está vacío")
        body, content_type = self._multipart(
            [
                ("language", _clean_lang(language, "language")),
                ("response_format", response_format),
                ("temperature", str(float(temperature))),
            ],
            filename=filename,
            audio=audio,
        )
        raw, _headers, _status = self._request(
            "POST",
            "/v1/audio/transcriptions",
            body=body,
            headers={"Content-Type": content_type, "Accept": "application/json"},
        )
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            text = raw.decode("utf-8", errors="replace").strip()
            if text:
                return text
            raise SeamlessError("La respuesta de /v1/audio/transcriptions está vacía")
        if isinstance(data, dict):
            value = data.get("text")
            if isinstance(value, str):
                return value.strip()
        raise SeamlessError("La respuesta de /v1/audio/transcriptions no contiene text")

    def synthesize(self, text: str, *, target_lang: str = "spa", speaker_id: int = 0) -> bytes:
        if not text.strip():
            raise ValueError("el texto a sintetizar está vacío")
        payload = {
            "text": text,
            "target_lang": _clean_lang(target_lang, "target_lang"),
            "speaker_id": _as_int(speaker_id, "speaker_id", 0, 199),
        }
        raw, headers, _status = self._request(
            "POST",
            "/v1/audio/speech",
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "audio/wav"},
        )
        return self._expect_audio(raw, headers, "/v1/audio/speech")

    def speech_translate(
        self,
        audio: bytes,
        *,
        source_lang: str,
        target_lang: str,
        speaker_id: int = 0,
        filename: str = "audio.wav",
    ) -> bytes:
        if not audio:
            raise ValueError("el audio está vacío")
        body, content_type = self._multipart(
            [
                ("source_lang", _clean_lang(source_lang, "source_lang")),
                ("target_lang", _clean_lang(target_lang, "target_lang")),
                ("speaker_id", str(_as_int(speaker_id, "speaker_id", 0, 199))),
            ],
            filename=filename,
            audio=audio,
        )
        raw, headers, _status = self._request(
            "POST",
            "/v1/audio/translations",
            body=body,
            headers={"Content-Type": content_type, "Accept": "audio/wav"},
        )
        return self._expect_audio(raw, headers, "/v1/audio/translations")

    # -- conversación ---------------------------------------------------------

    def transcribe_turn(
        self, audio: bytes, *, source_lang: str, target_lang: str, filename: str = "turno.wav"
    ) -> tuple[str, str]:
        """Devuelve (texto original, texto traducido) para los subtítulos."""
        source_text = self.transcribe(audio, language=source_lang, filename=filename)
        if not source_text:
            return "", ""
        translated_text = self.translate_text(source_text, source_lang, target_lang)
        return source_text, translated_text

    def _cascade(
        self,
        audio: bytes,
        *,
        source_lang: str,
        target_lang: str,
        speaker_id: int,
        filename: str,
        source_text: str | None = None,
        warnings: list[str] | None = None,
    ) -> TurnResult:
        started = time.monotonic()
        notes = list(warnings or [])
        if source_text is None:
            source_text = self.transcribe(audio, language=source_lang, filename=filename)
        if not source_text:
            raise SeamlessError("ASR no devolvió texto; no se puede continuar por la cascada")
        translated_text = self.translate_text(source_text, source_lang, target_lang)
        translated_audio = self.synthesize(
            translated_text, target_lang=target_lang, speaker_id=speaker_id
        )
        return TurnResult(
            audio=translated_audio,
            audio_mime="audio/wav",
            source_text=source_text,
            translated_text=translated_text,
            pipeline="cascade",
            latency_ms=round((time.monotonic() - started) * 1000),
            warnings=notes,
        )

    def _s2st(
        self,
        audio: bytes,
        *,
        source_lang: str,
        target_lang: str,
        speaker_id: int,
        filename: str,
        fallback: bool,
        subtitles: bool,
        started: float | None = None,
        warnings: list[str] | None = None,
    ) -> TurnResult:
        """Ruta S2ST de SeamlessM4T con respaldo opcional por cascada."""
        started = time.monotonic() if started is None else started
        notes: list[str] = list(warnings or [])
        pool = ThreadPoolExecutor(max_workers=2)
        s2st_future = pool.submit(
            self.speech_translate,
            audio,
            source_lang=source_lang,
            target_lang=target_lang,
            speaker_id=speaker_id,
            filename=filename,
        )
        asr_future = (
            pool.submit(self.transcribe, audio, language=source_lang, filename=filename)
            if subtitles
            else None
        )
        try:
            try:
                translated_audio = s2st_future.result()
            except SeamlessError as exc:
                source_text: str | None = None
                if asr_future is not None:
                    try:
                        source_text = asr_future.result()
                    except SeamlessError:
                        source_text = None
                if fallback:
                    result = self._cascade(
                        audio,
                        source_lang=source_lang,
                        target_lang=target_lang,
                        speaker_id=speaker_id,
                        filename=filename,
                        source_text=source_text,
                        warnings=notes
                        + [f"S2ST falló ({exc}); se usó ASR → T2TT → TTS"],
                    )
                    result.latency_ms = round((time.monotonic() - started) * 1000)
                    return result
                raise

            source_text = ""
            translated_text = ""
            if asr_future is not None:
                try:
                    source_text = asr_future.result()
                except SeamlessError as exc:
                    notes.append(f"ASR no disponible para subtítulos: {exc}")
                if source_text:
                    try:
                        translated_text = self.translate_text(
                            source_text, source_lang, target_lang
                        )
                    except SeamlessError as exc:
                        notes.append(f"T2TT no disponible para subtítulos: {exc}")
            return TurnResult(
                audio=translated_audio,
                audio_mime="audio/wav",
                source_text=source_text,
                translated_text=translated_text,
                pipeline="s2st",
                latency_ms=round((time.monotonic() - started) * 1000),
                warnings=notes,
            )
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def converse(
        self,
        audio: bytes,
        *,
        source_lang: str,
        target_lang: str,
        speaker_id: int = 0,
        filename: str = "turno.wav",
        pipeline: str | None = None,
        fallback: bool = True,
        subtitles: bool = True,
        on_audio=None,
        text_only: bool = False,
    ) -> TurnResult:
        """Ejecuta un turno completo.

        La ruta ``local`` usa Whisper base + Opus-MT es↔en + Piper instalados
        con la app. En ``s2st`` la voz traducida sale de
        /v1/audio/translations y los subtítulos (opcionales) usan ASR + T2TT.
        En ``cascade`` se usa ASR → T2TT → TTS. Si la ruta local no está
        disponible o falla y ``fallback`` está activo, se reintenta con
        SeamlessM4T (S2ST y, si también falla, cascada).
        """
        pipeline = (pipeline or "local").strip().lower()
        if pipeline not in _PIPELINES:
            raise ValueError("pipeline debe ser 'local', 's2st' o 'cascade'")
        src = _clean_lang(source_lang, "source_lang")
        tgt = _clean_lang(target_lang, "target_lang")

        if text_only:
            started = time.monotonic()
            source_text = self.transcribe(audio, language=src, filename=filename)
            translated_text = self.translate_text(source_text, src, tgt)
            return TurnResult(
                audio=b"", source_text=source_text, translated_text=translated_text,
                pipeline="text", latency_ms=round((time.monotonic() - started) * 1000),
            )

        if pipeline == "cascade":
            return self._cascade(
                audio, source_lang=src, target_lang=tgt, speaker_id=speaker_id, filename=filename
            )

        if pipeline == "s2st":
            return self._s2st(
                audio,
                source_lang=src,
                target_lang=tgt,
                speaker_id=speaker_id,
                filename=filename,
                fallback=fallback,
                subtitles=subtitles,
            )

        started = time.monotonic()
        emitted = False
        def emit(chunk):
            nonlocal emitted
            on_audio(chunk)
            emitted = True
        try:
            local = local_pipeline.get_default_pipeline()
            turn = local.converse(
                audio,
                source_lang=src,
                target_lang=tgt,
                filename=filename,
                timeout=float(self.timeout),
                on_audio=emit if on_audio is not None else None,
            )
        except local_pipeline.LocalPipelineError as exc:
            if not fallback or emitted:
                raise SeamlessError(
                    f"El motor rápido local no pudo traducir el turno: {exc}"
                ) from exc
            notes = [
                f"Ruta rápida local no disponible ({exc}); se usó SeamlessM4T"
            ]
            return self._s2st(
                audio,
                source_lang=src,
                target_lang=tgt,
                speaker_id=speaker_id,
                filename=filename,
                fallback=True,
                subtitles=subtitles,
                started=started,
                warnings=notes,
            )
        return TurnResult(
            audio=turn.audio,
            audio_mime=turn.audio_mime,
            source_text=turn.source_text,
            translated_text=turn.translated_text,
            pipeline="local",
            latency_ms=turn.latency_ms
            or round((time.monotonic() - started) * 1000),
            warnings=[],
        )


# ------------------------------------------------------------------ CLI del driver


def _read_audio_arg(path: str) -> bytes:
    try:
        return Path(path).expanduser().read_bytes()
    except OSError as exc:
        raise SystemExit(f"Error: no puedo leer {path}: {exc}") from exc


def _write_audio_arg(path: str, data: bytes) -> None:
    target = Path(path).expanduser()
    try:
        target.write_bytes(data)
    except OSError as exc:
        raise SystemExit(f"Error: no puedo escribir {path}: {exc}") from exc


def _driver_from_args(args: argparse.Namespace) -> SeamlessDriver:
    config = ConfigStore(Path(args.config).expanduser() if args.config else None).get()
    base_url = args.url or config["base_url"]
    return SeamlessDriver(
        base_url,
        api_key=config.get("api_key", ""),
        timeout=float(args.timeout or config["timeout_s"]),
    )


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Driver de línea de comandos para la API SeamlessM4T"
    )
    parser.add_argument("--url", help="URL base (por defecto la configurada o http://127.0.0.1:8081)")
    parser.add_argument("--config", help="ruta alternativa de config.json")
    parser.add_argument("--timeout", type=float, help="timeout en segundos")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("health", help="comprobar /health")
    sub.add_parser("models", help="listar /v1/models")

    p_translate = sub.add_parser("translate", help="T2TT con /v1/translate o /v1/responses")
    p_translate.add_argument("text")
    p_translate.add_argument("--from", dest="source", default="spa")
    p_translate.add_argument("--to", dest="target", default="eng")
    p_translate.add_argument("--responses", action="store_true", help="usar /v1/responses")

    p_asr = sub.add_parser("asr", help="transcribir un archivo de audio")
    p_asr.add_argument("audio")
    p_asr.add_argument("--lang", default="spa")

    p_tts = sub.add_parser("tts", help="sintetizar texto a voz")
    p_tts.add_argument("text")
    p_tts.add_argument("--lang", default="spa")
    p_tts.add_argument("--speaker", type=int, default=0)
    p_tts.add_argument("-o", "--output", default="speech.wav")

    p_s2st = sub.add_parser("s2st", help="traducir voz a voz")
    p_s2st.add_argument("audio")
    p_s2st.add_argument("--from", dest="source", default="spa")
    p_s2st.add_argument("--to", dest="target", default="eng")
    p_s2st.add_argument("--speaker", type=int, default=0)
    p_s2st.add_argument("-o", "--output", default="translated.wav")

    p_config = sub.add_parser("config", help="ver o cambiar la configuración guardada")
    config_sub = p_config.add_subparsers(dest="config_action", required=True)
    config_sub.add_parser("show", help="mostrar la configuración")
    p_set = config_sub.add_parser("set", help="cambiar uno o más valores", )
    p_set.add_argument("pairs", nargs="+", metavar="CLAVE=VALOR")

    args = parser.parse_args(argv)

    try:
        if args.command == "config":
            store = ConfigStore(Path(args.config).expanduser() if args.config else None)
            if args.config_action == "show":
                print(json.dumps(store.get(), indent=2, ensure_ascii=False))
                return 0
            patch: dict[str, Any] = {}
            for pair in args.pairs:
                if "=" not in pair:
                    raise ValueError(f"esperaba CLAVE=VALOR, recibí {pair!r}")
                key, value = pair.split("=", 1)
                patch[key.strip()] = value
            print(json.dumps(store.update(patch), indent=2, ensure_ascii=False))
            return 0
        if args.command == "health":
            print(json.dumps(_driver_from_args(args).health(), indent=2, ensure_ascii=False))
            return 0
        if args.command == "models":
            print(json.dumps(_driver_from_args(args).models(), indent=2, ensure_ascii=False))
            return 0
        if args.command == "translate":
            driver = _driver_from_args(args)
            if args.responses:
                result = driver.translate_responses(args.text, args.source, args.target)
            else:
                result = driver.translate_text(args.text, args.source, args.target)
            print(result)
            return 0
        if args.command == "asr":
            text = _driver_from_args(args).transcribe(
                _read_audio_arg(args.audio), language=args.lang, filename=args.audio
            )
            print(text)
            return 0
        if args.command == "tts":
            data = _driver_from_args(args).synthesize(
                args.text, target_lang=args.lang, speaker_id=args.speaker
            )
            _write_audio_arg(args.output, data)
            print(f"Audio guardado en {args.output} ({len(data)} bytes)", file=sys.stderr)
            return 0
        if args.command == "s2st":
            data = _driver_from_args(args).speech_translate(
                _read_audio_arg(args.audio),
                source_lang=args.source,
                target_lang=args.target,
                speaker_id=args.speaker,
                filename=args.audio,
            )
            _write_audio_arg(args.output, data)
            print(f"Audio traducido en {args.output} ({len(data)} bytes)", file=sys.stderr)
            return 0
    except (SeamlessError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(cli())
