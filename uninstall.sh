#!/usr/bin/env bash
# Desinstala Seamless Driver del usuario actual.
set -euo pipefail

PURGE=0
for arg in "$@"; do
  case "$arg" in
    --purge) PURGE=1 ;;
    -h|--help)
      cat <<'EOF'
Uso: ./uninstall.sh [--purge]

Elimina la app, el servicio y los lanzadores instalados para el usuario.
Detiene el puente y descarga los dispositivos virtuales de PipeWire.
Con --purge también borra ~/.config/seamless-driver y la caché de modelos.
EOF
      exit 0
      ;;
    *) echo "Opción desconocida: $arg" >&2; exit 2 ;;
  esac
done

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
STATE_HOME="${XDG_STATE_HOME:-$HOME/.local/state}"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$DATA_HOME/seamless-driver"
ICON_FILE="$DATA_HOME/icons/hicolor/scalable/apps/io.github.seamlessdriver.App.svg"
DESKTOP_FILE="$DATA_HOME/applications/seamless-driver.desktop"
LAUNCHER="$BIN_DIR/seamless-driver"
UNIT_FILE="$CONFIG_HOME/systemd/user/seamless-driver-daemon.service"

# Cerrar la ventana solo la oculta: si no se cierra la interfaz, seguiría abierta
# con el código anterior.
close_running_app() {
  local app_id=io.github.seamlessdriver.App
  command -v gdbus >/dev/null 2>&1 || return 0
  running() {
    [[ "$(gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
      --method org.freedesktop.DBus.NameHasOwner "$app_id" 2>/dev/null)" == "(true,)" ]]
  }
  running || return 0
  gdbus call --session --dest "$app_id" --object-path "/${app_id//.//}" \
    --method org.gtk.Actions.Activate quit '[]' '{}' >/dev/null 2>&1 || true
  for _ in {1..25}; do
    running || { echo "Se cerró la ventana de Seamless Driver que estaba abierta."; return 0; }
    sleep 0.2
  done
  echo "Aviso: Seamless Driver sigue abierto; ciérralo con Ctrl+Q para ver los cambios." >&2
}

close_running_app

if command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
  if systemctl --user list-unit-files seamless-driver-daemon.service >/dev/null 2>&1; then
    systemctl --user stop seamless-driver-daemon.service >/dev/null 2>&1 || true
    systemctl --user disable seamless-driver-daemon.service >/dev/null 2>&1 || true
  fi
fi

# Si la app arrancó el daemon sin systemd, se detiene con SIGTERM para que
# cierre el puente y descargue sus módulos.
PIDS=()
if command -v pgrep >/dev/null 2>&1; then
  while read -r pid; do
    [[ -n "$pid" ]] || continue
    PIDS+=("$pid")
    kill -TERM "$pid" 2>/dev/null || true
  done < <(pgrep -f "$APP_DIR/(src/seamless_driver/web/)?daemon.py" 2>/dev/null || true)
fi
if [[ ${#PIDS[@]} -gt 0 ]]; then
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    alive=0
    for pid in "${PIDS[@]}"; do
      if kill -0 "$pid" 2>/dev/null; then
        alive=1
        break
      fi
    done
    [[ "$alive" -eq 0 ]] && break
    sleep 0.2
  done
fi

for daemon in "$APP_DIR/src/seamless_driver/web/daemon.py" "$APP_DIR/daemon.py"; do
  if [[ -f "$daemon" ]]; then
    python3 "$daemon" --teardown-audio >/dev/null 2>&1 || true
    break
  fi
done

rm -f "$LAUNCHER" "$DESKTOP_FILE" "$ICON_FILE" "$UNIT_FILE"
rm -rf "$APP_DIR" "$STATE_HOME/seamless-driver"

if command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
  systemctl --user daemon-reload >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$DATA_HOME/applications" >/dev/null 2>&1 || true
fi

if [[ "$PURGE" -eq 1 ]]; then
  rm -rf "$CONFIG_HOME/seamless-driver"
  rm -rf "${XDG_CACHE_HOME:-$HOME/.cache}/seamless-driver"
  echo "Configuración, preferencias y caché de modelos eliminadas."
else
  echo "Se conservó la configuración en $CONFIG_HOME/seamless-driver (usa --purge para borrarla)."
fi
echo "Seamless Driver desinstalado."
