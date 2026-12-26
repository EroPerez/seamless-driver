#!/usr/bin/env python3
"""Servidor MCP de Seamless Driver, por entrada y salida estándar.

    claude mcp add seamless-driver -- python3 src/seamless_driver/mcp/server.py

Solo biblioteca estándar, como el resto del servicio. Atiende a los clientes de
la versión 2026-07-28 del protocolo, sin saludo inicial, y a los anteriores, que
empiezan con ``initialize``.
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

import argparse
import json
import os
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, BinaryIO

from seamless_driver.core.config import ConfigStore
from seamless_driver.mcp.tools import INSTRUCTIONS, OPTIMIZE, TOOLS, ToolError, Toolbox

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
INFO = {"name": "seamless-driver", "title": "Seamless Driver", "version": "1.0.0"}
CAPABILITIES = {"tools": {}, "prompts": {}}
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CACHEABLE = ("server/discover", "tools/list", "prompts/list")
PROMPTS = [{
    "name": "optimizar", "title": "Buscar los ajustes óptimos",
    "description": "Mide este equipo y propone los mejores ajustes de Seamless Driver.",
    "arguments": [{"name": "prioridad", "description": "rapidez, precisión, poco procesador o equilibrio",
                   "required": False}],
}]


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.error = {"code": code, "message": message, **({"data": data} if data is not None else {})}


class Server:
    def __init__(self, toolbox: Toolbox, output: BinaryIO) -> None:
        self.toolbox = toolbox
        self._output = output
        self._write_lock = threading.Lock()
        # Un hilo aparte: durante una medida se sigue atendiendo a ping y a las cancelaciones.
        self._jobs = ThreadPoolExecutor(max_workers=1, thread_name_prefix="seamless-mcp")
        self._running: dict[Any, threading.Event] = {}

    def _send(self, message: dict[str, Any]) -> None:
        raw = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode("utf-8") + b"\n"
        with self._write_lock:
            try:
                self._output.write(raw)
                self._output.flush()
            except (OSError, ValueError):
                pass  # el cliente se fue; el bucle de lectura termina solo

    def serve(self, source: BinaryIO) -> None:
        try:
            for line in source:
                if line.strip():
                    self._receive(line)
        finally:
            for cancel in list(self._running.values()):
                cancel.set()
            self._jobs.shutdown(wait=True, cancel_futures=True)
            self.toolbox.close()

    def _receive(self, line: bytes) -> None:
        try:
            message = json.loads(line)
        except ValueError:
            self._send({"id": None, "error": {"code": -32700, "message": "JSON inválido"}})
            return
        if not isinstance(message, dict) or not isinstance(message.get("method"), str):
            if not (isinstance(message, dict) and ("result" in message or "error" in message)):
                self._send({"id": None, "error": {"code": -32600, "message": "Petición inválida"}})
            return
        method, params = message["method"], message.get("params") or {}
        if "id" not in message:
            if method == "notifications/cancelled" and isinstance(params, dict):
                cancel = self._running.get(params.get("requestId"))
                if cancel is not None:
                    cancel.set()
            return
        request_id = message["id"]
        try:
            if not isinstance(params, dict):
                raise RpcError(-32602, "params debe ser un objeto")
            meta = params.get("_meta")
            meta = meta if isinstance(meta, dict) else {}
            version = meta.get(VERSION_KEY)
            if version is not None and version != MODERN:
                raise RpcError(-32022, "Unsupported protocol version", {"supported": [MODERN], "requested": version})
            if method == "tools/call":
                self._start_tool(request_id, params, meta, modern=version is not None)
                return
            result = self._result(method, params)
        except RpcError as exc:
            self._send({"id": request_id, "error": exc.error})
            return
        if version is not None:
            result = self._modern(result)
            if method in CACHEABLE:
                result.update(ttlMs=3_600_000, cacheScope="public")
        self._send({"id": request_id, "result": result})

    @staticmethod
    def _modern(result: dict[str, Any]) -> dict[str, Any]:
        return {"resultType": "complete", **result, "_meta": {"io.modelcontextprotocol/serverInfo": INFO}}

    @staticmethod
    def _result(method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            wanted = params.get("protocolVersion")
            return {"protocolVersion": wanted if wanted in LEGACY else LEGACY[0], "capabilities": CAPABILITIES,
                    "serverInfo": INFO, "instructions": INSTRUCTIONS}
        if method == "server/discover":
            return {"supportedVersions": [MODERN], "capabilities": CAPABILITIES, "instructions": INSTRUCTIONS}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "prompts/list":
            return {"prompts": PROMPTS}
        if method == "prompts/get":
            if params.get("name") != PROMPTS[0]["name"]:
                raise RpcError(-32602, f"No existe la indicación «{params.get('name')}»")
            priority = str((params.get("arguments") or {}).get("prioridad") or "equilibrio")
            return {"description": PROMPTS[0]["description"], "messages": [
                {"role": "user", "content": {"type": "text", "text": OPTIMIZE.format(priority=priority)}}]}
        raise RpcError(-32601, f"Método desconocido: {method}")

    def _start_tool(self, request_id: Any, params: dict[str, Any], meta: dict[str, Any], *, modern: bool) -> None:
        name, arguments = params.get("name"), params.get("arguments") or {}
        if name not in [tool["name"] for tool in TOOLS]:
            raise RpcError(-32602, f"No existe la herramienta «{name}»")
        if not isinstance(arguments, dict):
            raise RpcError(-32602, "arguments debe ser un objeto")
        cancel = self._running[request_id] = threading.Event()
        self._jobs.submit(self._run_tool, request_id, name, arguments, meta.get("progressToken"), cancel, modern)

    def _run_tool(self, request_id: Any, name: str, arguments: dict[str, Any], token: Any,
                  cancel: threading.Event, modern: bool) -> None:
        steps, last = 0, ""

        def progress(message: str) -> None:
            nonlocal steps, last
            if token is None or message == last or cancel.is_set():
                return
            steps, last = steps + 1, message
            self._send({"method": "notifications/progress",
                        "params": {"progressToken": token, "progress": steps, "message": message}})

        try:
            if cancel.is_set():
                return
            try:
                value = self.toolbox.call(name, arguments, cancel=cancel, progress=progress)
                result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False, indent=1)}],
                          "structuredContent": value, "isError": False}
            except ToolError as exc:
                result = {"content": [{"type": "text", "text": str(exc)}], "isError": True}
            except Exception as exc:  # el servidor debe seguir atendiendo
                traceback.print_exc()
                result = {"content": [{"type": "text", "text": f"Error interno: {exc}"}], "isError": True}
            if not cancel.is_set():  # una petición cancelada no se responde
                self._send({"id": request_id, "result": self._modern(result) if modern else result})
        finally:
            self._running.pop(request_id, None)


def _private_streams() -> tuple[BinaryIO, BinaryIO]:
    """Aparta la entrada y la salida del protocolo: ni un print ni un proceso hijo pueden usarlas."""
    source, output = os.fdopen(os.dup(0), "rb"), os.fdopen(os.dup(1), "wb")
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return source, output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Servidor MCP de Seamless Driver")
    parser.add_argument("--config", type=Path, help="ruta alternativa de config.json, si la app no está abierta")
    args = parser.parse_args(argv)
    source, output = _private_streams()
    try:
        Server(Toolbox(ConfigStore(args.config.expanduser() if args.config else None)), output).serve(source)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
