#!/usr/bin/env bash
# Instala Seamless Driver para el usuario actual en Linux (PipeWire/PulseAudio).
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
NO_SYSTEMD=0
DAEMON_PORT="${SEAMLESS_DRIVER_DAEMON_PORT:-8766}"

uso() {
  cat <<'EOF'
Uso: ./install.sh [--no-systemd]

Instala la app de escritorio Seamless Driver, el servicio local y los
lanzadores en el directorio del usuario actual. No necesita root.

Opciones:
  --no-systemd   No instala ni arranca el servicio de usuario de systemd
                 (útil en contenedores o pruebas aisladas).
  -h, --help     Muestra esta ayuda.
EOF
}

for arg in "$@"; do
  case "$arg" in
    --no-systemd) NO_SYSTEMD=1 ;;
    -h|--help) uso; exit 0 ;;
    *) echo "Opción desconocida: $arg" >&2; uso >&2; exit 2 ;;
  esac
done

for bin in python3 pactl parec paplay; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    echo "Falta el comando '$bin'." >&2
    echo "En Fedora instala: sudo dnf install pipewire pulseaudio-utils python3-gobject gtk4 libadwaita" >&2
    exit 1
  fi
done
if ! python3 -c 'import gi; gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); from gi.repository import Gtk, Adw' >/dev/null 2>&1; then
  echo "Faltan las bibliotecas GTK4/libadwaita para Python (gi)." >&2
  echo "En Fedora instala: sudo dnf install python3-gobject gtk4 libadwaita" >&2
  exit 1
fi

PYTHON="$(command -v python3)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
STATE_HOME="${XDG_STATE_HOME:-$HOME/.local/state}"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$DATA_HOME/seamless-driver"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
APPLICATIONS_DIR="$DATA_HOME/applications"
UNIT_DIR="$CONFIG_HOME/systemd/user"
LAUNCHER="$BIN_DIR/seamless-driver"
DESKTOP_FILE="$APPLICATIONS_DIR/seamless-driver.desktop"
ICON_FILE="$ICON_DIR/io.github.seamlessdriver.App.svg"
UNIT_FILE="$UNIT_DIR/seamless-driver-daemon.service"

render() {
  # render <plantilla> <destino> CLAVE=valor ...
  local template="$1" destination="$2"
  shift 2
  "$PYTHON" - "$template" "$destination" "$@" <<'PY'
import sys
from pathlib import Path

template = Path(sys.argv[1])
destination = Path(sys.argv[2])
text = template.read_text(encoding="utf-8")
for item in sys.argv[3:]:
    key, value = item.split("=", 1)
    text = text.replace(f"@{key}@", value)
destination.parent.mkdir(parents=True, exist_ok=True)
destination.write_text(text, encoding="utf-8")
PY
}

echo "Instalando Seamless Driver en $APP_DIR…"
install -d "$APP_DIR/static" "$APP_DIR/assets" "$BIN_DIR" "$ICON_DIR" "$APPLICATIONS_DIR"
for file in seamless_driver.py virtual_audio.py audio_bridge.py daemon.py desktop.py app.py; do
  install -m 0755 "$SCRIPT_DIR/$file" "$APP_DIR/$file"
done
install -m 0644 "$SCRIPT_DIR"/static/* "$APP_DIR/static/"
install -m 0644 "$SCRIPT_DIR/assets/io.github.seamlessdriver.App.svg" "$APP_DIR/assets/"
install -m 0644 "$SCRIPT_DIR/README.md" "$APP_DIR/README.md"
install -m 0644 "$SCRIPT_DIR/assets/io.github.seamlessdriver.App.svg" "$ICON_FILE"

cat > "$LAUNCHER" <<EOF
#!/usr/bin/env bash
exec "$PYTHON" "$APP_DIR/desktop.py" "\$@"
EOF
chmod 0755 "$LAUNCHER"

render "$SCRIPT_DIR/packaging/seamless-driver.desktop.in" "$DESKTOP_FILE" "EXEC=$LAUNCHER"
chmod 0644 "$DESKTOP_FILE"

if [[ "$NO_SYSTEMD" -eq 0 ]]; then
  install -d "$UNIT_DIR"
  render "$SCRIPT_DIR/packaging/seamless-driver-daemon.service.in" "$UNIT_FILE" \
    "PYTHON=$PYTHON" "APP_DIR=$APP_DIR" "DAEMON_PORT=$DAEMON_PORT"
  chmod 0644 "$UNIT_FILE"
  if command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
    systemctl --user daemon-reload
    systemctl --user enable seamless-driver-daemon.service >/dev/null 2>&1 || true
    if ! systemctl --user restart seamless-driver-daemon.service; then
      echo "Aviso: no se pudo arrancar el servicio systemd de usuario; se iniciará al abrir la app." >&2
    fi
  else
    echo "Aviso: no hay sesión de systemd de usuario; el servicio se iniciará al abrir la app." >&2
  fi
fi

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPLICATIONS_DIR" >/dev/null 2>&1 || true
fi

mkdir -p "$STATE_HOME/seamless-driver"

cat <<EOF
Seamless Driver instalado.

  App de escritorio:  $LAUNCHER
  Menú de aplicaciones: Seamless Driver
  Servicio local:     http://127.0.0.1:${DAEMON_PORT}
  Datos:              $APP_DIR
  Configuración:      $CONFIG_HOME/seamless-driver/config.json

Abre «Seamless Driver» desde el menú de aplicaciones o ejecuta:
  $LAUNCHER

Después, en tu app de llamadas elige:
  Micrófono → Seamless Driver Mic
  Altavoz   → Seamless Driver Call
EOF
