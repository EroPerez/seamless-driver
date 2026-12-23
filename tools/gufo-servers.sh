#!/usr/bin/env bash
# Compila y ejecuta con podman los servidores de la extensión seamless_m4t_v2 de
# Gufo; «Detectar Gufo», en Ajustes, los encuentra. Solo escuchan en 127.0.0.1.
# Conviven con strix-serve, que sirve el LLM en el puerto 8080.
#
#   tools/gufo-servers.sh build                  compila (o recompila) la extensión
#   tools/gufo-servers.sh start [s2st|asr|tts]…  arranca todos o solo los indicados
#   tools/gufo-servers.sh stop  [s2st|asr|tts]…
#   tools/gufo-servers.sh status
#
# Cada servidor carga su propia copia del modelo. Variables:
#   GUFO_EXTENSION_DIR  carpeta seamless_m4t_v2 de gufo-extensions
#   GUFO_SEAMLESS_MODEL archivo .gguf del modelo
#   GUFO_IMAGE          imagen de Gufo
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
EXTENSION="${GUFO_EXTENSION_DIR:-$ROOT/gufo-extensions/extensions/seamless_m4t_v2}"
MODEL="${GUFO_SEAMLESS_MODEL:-$ROOT/voxbridge_seamless_m4t/models/seamless-m4t-v2-large-f16.gguf}"
export GUFO_IMAGE="${GUFO_IMAGE:-ghcr.io/gufo-org/toolboxes/gufo-runtime:latest}"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/seamless-driver-gufo"
PREFIX="seamless-driver-gufo"
declare -A PORTS=([s2st]=8095 [asr]=8096 [tts]=8097)

die() { echo "Error: $*" >&2; exit 1; }

build() {
  [[ -f "$EXTENSION/extension.json" ]] || die "no encuentro la extensión en $EXTENSION (usa GUFO_EXTENSION_DIR)"
  mkdir -p "$CACHE/extensions" "$CACHE/bin"
  echo "Compilando la extensión y seamless_server (puede tardar un minuto)…"
  local failed=0 extension_pid server_pid
  podman run --rm --userns=keep-id:uid=1000,gid=1000 -e GUFO_EXTENSIONS_DIR=/ext-out \
    -v "$EXTENSION:/src/seamless_m4t_v2:ro,z" -v "$CACHE/extensions:/ext-out:z" \
    "$GUFO_IMAGE" gufo extension install /src/seamless_m4t_v2 --yes >"$CACHE/extension.log" 2>&1 &
  extension_pid=$!
  MAIN=seamless_server bash "$EXTENSION/tools/build_cli_gpu.sh" "$CACHE/bin/seamless_server" \
    >"$CACHE/server.log" 2>&1 &
  server_pid=$!
  wait "$extension_pid" || { echo "Falló la extensión: $CACHE/extension.log" >&2; failed=1; }
  wait "$server_pid" || { echo "Falló seamless_server: $CACHE/server.log" >&2; failed=1; }
  [[ "$failed" -eq 0 ]] || exit 1
  echo "Compilado en $CACHE"
}

start() {
  [[ -f "$MODEL" ]] || die "no encuentro el modelo en $MODEL (usa GUFO_SEAMLESS_MODEL)"
  [[ -x "$CACHE/bin/seamless_server" && -d "$CACHE/extensions/seamless_m4t_v2" ]] || build
  local name command
  for name in "$@"; do
    if podman container exists "$PREFIX-$name"; then
      echo "$name ya existe; usa «stop $name» para reiniciarlo"
      continue
    fi
    if [[ "$name" == s2st ]]; then
      command=(/tools/seamless_server /model/seamless.gguf --host 0.0.0.0 --port 8080)
    else
      command=(gufo serve --host 0.0.0.0 --port 8080 "$name" --model /model)
    fi
    podman run -d --rm --init --name "$PREFIX-$name" --userns=keep-id:uid=1000,gid=1000 \
      --device /dev/kfd --device /dev/dri --group-add keep-groups --ulimit memlock=-1:-1 \
      --security-opt label=disable -e GUFO_EXTENSIONS_DIR=/extensions \
      -v "$MODEL:/model/seamless.gguf:ro" -v "$CACHE/extensions:/extensions:ro" \
      -v "$CACHE/bin:/tools:ro" -p "127.0.0.1:${PORTS[$name]}:8080" \
      "$GUFO_IMAGE" "${command[@]}" >/dev/null
  done
  for name in "$@"; do wait_ready "$name"; done
}

wait_ready() {
  local _
  for _ in {1..60}; do
    if curl -fsm 2 "http://127.0.0.1:${PORTS[$1]}/health" >/dev/null 2>&1; then
      echo "$1 listo en http://127.0.0.1:${PORTS[$1]}"
      return 0
    fi
    podman container exists "$PREFIX-$1" || die "$1 terminó al arrancar"
    sleep 1
  done
  die "$1 no responde; revisa: podman logs $PREFIX-$1"
}

action="${1:-}"
[[ $# -gt 0 ]] && shift
[[ $# -gt 0 ]] || set -- s2st asr tts
for name in "$@"; do
  [[ -n "${PORTS[$name]:-}" ]] || die "servidor desconocido: $name (usa s2st, asr o tts)"
done
case "$action" in
  build) build ;;
  start) start "$@" ;;
  stop) for name in "$@"; do podman stop --ignore "$PREFIX-$name" >/dev/null; echo "$name detenido"; done ;;
  status) podman ps --filter "name=^$PREFIX-" --format '{{.Names}}  {{.Status}}  {{.Ports}}' ;;
  *) sed -n '2,15p' "$0"; exit 2 ;;
esac
