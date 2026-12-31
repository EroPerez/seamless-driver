#!/usr/bin/env bash
# Instala Seamless Driver para el usuario actual en Linux (PipeWire/PulseAudio).
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
NO_SYSTEMD=0
SKIP_MODELS=0
NO_GUI=0
WITH_OPENVOICE=0
LANGUAGES=spa,eng
ENGINES=""
DAEMON_PORT="${SEAMLESS_DRIVER_DAEMON_PORT:-8766}"
MODELS_SOURCE="${SEAMLESS_DRIVER_MODELS_SOURCE:-}"

uso() {
  cat <<'EOF'
Uso: ./install.sh [--languages LISTA] [--engines LISTA] [--no-systemd]
                    [--skip-models] [--models-source DIR] [--with-openvoice]

Instala la app de escritorio Seamless Driver, el servicio local y los
lanzadores en el directorio del usuario actual. No necesita root.
También crea un entorno Python privado y descarga los modelos de voz y
traducción. Solo se usa Internet aquí: la app funciona sin conexión.
Si el sistema no tiene Python 3.11–3.13, o no puede crear entornos venv, se
descarga un CPython 3.12 privado con uv (instala uv en ~/.local/bin y el
Python en su directorio de datos; tampoco necesita root).

Opciones:
  --languages LISTA     Idiomas que se instalan, separados por comas
                        (por defecto spa,eng). Ejemplo: spa,eng,fra,deu
  --engines LISTA       Motores que se instalan (por defecto todos):
                        parakeet,whisper-turbo,tinyasr,whisper-base,opus,argos,piper,neutts,qwen
  --no-systemd          No instala ni arranca el servicio de usuario de systemd
                        (útil en contenedores o pruebas aisladas).
  --skip-models         Actualiza solo la app: no toca el entorno ni los modelos.
  --no-gui              Omite la app GTK, el lanzador y el .desktop: instala
                        solo el servicio local, el panel web y la CLI (útil en
                        servidores o equipos sin entorno gráfico).
  --with-openvoice      Instala también la clonación de voz con OpenVoice V2
                        (unos 5 GB más con español e inglés).
  --models-source DIR   Copia los modelos desde un directorio local ya
                        verificado en vez de descargarlos de Internet.
                        También se puede usar SEAMLESS_DRIVER_MODELS_SOURCE=DIR.
  -h, --help            Muestra esta ayuda.

Variables de entorno:
  SEAMLESS_DRIVER_DAEMON_PORT    Puerto del servicio local (8766 por defecto).
  SEAMLESS_DRIVER_MODELS_SOURCE  Carpeta local de modelos ya verificada.
  SEAMLESS_DRIVER_LOCAL_PYTHON   Ruta de un CPython 3.11–3.13 para los motores
                                 locales (útil si tu python3 es de otra versión
                                 o no hay binarios con nombre de versión).
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --no-systemd) NO_SYSTEMD=1 ;;
    --skip-models) SKIP_MODELS=1 ;;
    --no-gui) NO_GUI=1 ;;
    --with-openvoice) WITH_OPENVOICE=1 ;;
    --languages=*) LANGUAGES="${1#*=}" ;;
    --engines=*) ENGINES="${1#*=}" ;;
    --languages|--engines)
      if [[ $# -lt 2 ]]; then
        echo "Falta la lista después de $1." >&2
        exit 2
      fi
      if [[ "$1" == --languages ]]; then LANGUAGES="$2"; else ENGINES="$2"; fi
      shift
      ;;
    --models-source=*) MODELS_SOURCE="${1#*=}" ;;
    --models-source)
      if [[ $# -lt 2 ]]; then
        echo "Falta el directorio después de --models-source." >&2
        uso >&2
        exit 2
      fi
      MODELS_SOURCE="$2"
      shift
      ;;
    -h|--help) uso; exit 0 ;;
    *) echo "Opción desconocida: $1" >&2; uso >&2; exit 2 ;;
  esac
  shift
done

os_release_field() {
  # os_release_field <campo> imprime el valor de /etc/os-release sin comillas.
  local field="$1" value=""
  [[ -r /etc/os-release ]] || return 0
  value="$(sed -n "s/^${field}=//p" /etc/os-release | tail -n1)"
  value="${value%\"}"
  value="${value#\"}"
  printf '%s' "$value"
}

distro_family() {
  # Devuelve fedora, debian, arch, suse o vacío si se desconoce.
  local ids
  ids=" $(os_release_field ID) $(os_release_field ID_LIKE) "
  case "$ids" in
    *" fedora "*|*" rhel "*|*" centos "*) echo fedora ;;
    *" debian "*|*" ubuntu "*) echo debian ;;
    *" arch "*|*" manjaro "*|*" endeavouros "*) echo arch ;;
    *opensuse*|*" suse "*|*" sles "*) echo suse ;;
    *) echo "" ;;
  esac
}

hint_audio() {
  # Indica qué paquete trae pactl, parec, paplay y pacat en cada distribución.
  case "$(distro_family)" in
    fedora) echo "En Fedora/RHEL instala: sudo dnf install pipewire pipewire-pulseaudio pulseaudio-utils" ;;
    debian) echo "En Debian/Ubuntu instala: sudo apt install pipewire pipewire-pulse pulseaudio-utils" ;;
    arch)   echo "En Arch Linux instala: sudo pacman -S --needed pipewire pipewire-pulse libpulse" ;;
    suse)   echo "En openSUSE instala: sudo zypper install pipewire-pulseaudio pulseaudio-utils" ;;
    *)      echo "Instala las utilidades de cliente PipeWire/PulseAudio (pactl, parec, paplay, pacat) con el gestor de paquetes de tu distribución." ;;
  esac
}

hint_gtk() {
  # Indica qué paquetes traen PyGObject, GTK4 y libadwaita (typelibs) en cada distribución.
  case "$(distro_family)" in
    fedora) echo "En Fedora/RHEL instala: sudo dnf install python3-gobject gtk4 libadwaita" ;;
    debian) echo "En Debian/Ubuntu instala: sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1" ;;
    arch)   echo "En Arch Linux instala: sudo pacman -S --needed python-gobject gtk4 libadwaita" ;;
    suse)   echo "En openSUSE instala: sudo zypper install python3-gobject typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1" ;;
    *)      echo "Instala los enlaces de Python para GTK4 y libadwaita (PyGObject con sus typelibs) con el gestor de paquetes de tu distribución." ;;
  esac
}

if ! command -v python3 >/dev/null 2>&1; then
  echo "Falta el comando 'python3'." >&2
  echo "Instala Python 3 con el gestor de paquetes de tu distribución." >&2
  exit 1
fi
missing_audio=0
for bin in pactl parec paplay pacat; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    echo "Falta el comando '$bin'." >&2
    missing_audio=1
  fi
done
if [[ "$missing_audio" -eq 1 ]]; then
  if [[ "$NO_GUI" -eq 1 ]]; then
    # El daemon degrada con elegancia sin estas utilidades y la CLI no las
    # necesita: en modo --no-gui solo se avisa.
    echo "Aviso: sin pactl/parec/paplay/pacat el puente de llamadas no funcionará;" >&2
    echo "el panel web y la CLI sí." >&2
    hint_audio >&2
  else
    hint_audio >&2
    exit 1
  fi
fi
if [[ "$NO_GUI" -eq 0 ]] &&
  ! python3 -c 'import gi; gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); from gi.repository import Gtk, Adw' >/dev/null 2>&1; then
  echo "Faltan las bibliotecas GTK4/libadwaita para Python (gi)." >&2
  hint_gtk >&2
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

es_python_valido() {
  # es_python_valido <interprete>: CPython 3.11–3.13 con el módulo venv.
  "$1" -c 'import sys, venv
sys.exit(0 if sys.implementation.name == "cpython" and (3, 11) <= sys.version_info[:2] <= (3, 13) else 1)' \
    >/dev/null 2>&1
}

find_local_python() {
  if [[ -n "${SEAMLESS_DRIVER_LOCAL_PYTHON:-}" ]]; then
    if command -v "$SEAMLESS_DRIVER_LOCAL_PYTHON" >/dev/null 2>&1; then
      if es_python_valido "$(command -v "$SEAMLESS_DRIVER_LOCAL_PYTHON")"; then
        command -v "$SEAMLESS_DRIVER_LOCAL_PYTHON"
        return 0
      fi
      echo "Aviso: SEAMLESS_DRIVER_LOCAL_PYTHON=$SEAMLESS_DRIVER_LOCAL_PYTHON no es un CPython 3.11–3.13." >&2
      return 1
    fi
    echo "Aviso: SEAMLESS_DRIVER_LOCAL_PYTHON=$SEAMLESS_DRIVER_LOCAL_PYTHON no existe." >&2
    return 1
  fi
  local candidate
  # Algunas distribuciones (Arch, NixOS…) y entornos como pyenv o uv solo traen
  # «python3» o «python» sin sufijo de versión: también se les prueba, validando
  # que sea CPython 3.11–3.13 con venv.
  for candidate in python3.12 python3.13 python3.11 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 && es_python_valido "$candidate"; then
      command -v "$candidate"
      return 0
    fi
  done
  return 1
}

find_uv_python() {
  # Devuelve la ruta de un CPython 3.12 gestionado por uv, descargándolo si es
  # necesario. Si uv no está instalado, lo instala en el directorio del usuario
  # (~/.local/bin): no necesita root ni compilador. La descarga del Python es
  # una vez por usuario y queda reutilizable en el directorio de datos de uv.
  local uv_bin="" candidate
  for candidate in "$(command -v uv 2>/dev/null || true)" "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
    if [[ -n "$candidate" && -x "$candidate" ]]; then
      uv_bin="$candidate"
      break
    fi
  done
  if [[ -z "$uv_bin" ]]; then
    if ! command -v curl >/dev/null 2>&1; then
      echo "Aviso: necesito «curl» para descargar uv." >&2
      return 1
    fi
    echo "Instalando uv en el directorio del usuario (sin root)…" >&2
    # La salida del instalador va a stderr: stdout queda reservado para la ruta.
    if ! curl -LsSf https://astral.sh/uv/install.sh | UV_NO_MODIFY_PATH=1 sh >&2; then
      echo "Aviso: no se pudo instalar uv." >&2
      return 1
    fi
    for candidate in "$(command -v uv 2>/dev/null || true)" "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
      if [[ -n "$candidate" && -x "$candidate" ]]; then
        uv_bin="$candidate"
        break
      fi
    done
    if [[ -z "$uv_bin" ]]; then
      echo "Aviso: uv no se encontró después de instalarlo." >&2
      return 1
    fi
  fi
  echo "Descargando CPython 3.12 con uv…" >&2
  if ! "$uv_bin" python install 3.12; then
    echo "Aviso: uv no pudo descargar CPython 3.12." >&2
    return 1
  fi
  local py
  py="$("$uv_bin" python find 3.12 2>/dev/null || true)"
  if [[ -z "$py" ]] || ! es_python_valido "$py"; then
    echo "Aviso: uv no devolvió un CPython 3.11–3.13 utilizable." >&2
    return 1
  fi
  printf '%s\n' "$py"
}

install_local_runtime() {
  if [[ "$SKIP_MODELS" -eq 1 ]]; then
    echo "Entorno y modelos sin cambios (--skip-models)."
    return 0
  fi
  local local_python=""
  local_python="$(find_local_python || true)"
  if [[ -z "$local_python" ]]; then
    # Sin Python 3.11–3.13 en el sistema: se descarga uno privado con uv.
    local_python="$(find_uv_python || true)"
    if [[ -n "$local_python" ]]; then
      echo "Usaré el CPython privado de uv: $local_python"
    fi
  fi
  if [[ -z "$local_python" ]]; then
    echo "Aviso: no se encontró un CPython 3.11, 3.12 o 3.13 con el módulo venv" >&2
    echo "y tampoco pudo descargarse uno con uv (mira los avisos de arriba)." >&2
    echo "Instala uno de ellos y repite ./install.sh; sin él la app no puede traducir." >&2
    if [[ "$(distro_family)" == "debian" ]]; then
      echo "En Debian/Ubuntu prueba: sudo apt install python3.12 python3.12-venv (ajusta la versión a la tuya)." >&2
    fi
    echo "Si ya lo tienes instalado en otra ruta, indícalo con SEAMLESS_DRIVER_LOCAL_PYTHON=/ruta/al/python." >&2
    return 1
  fi

  local venv="$APP_DIR/venv"
  echo "Preparando los motores locales con $local_python…"
  if [[ ! -x "$venv/bin/python" ]]; then
    if ! "$local_python" -m venv "$venv"; then
      rm -rf "$venv"
      echo "Aviso: no se pudo crear el entorno privado $venv con $local_python." >&2
      # Reintento con el CPython de uv (p. ej. en Debian falta python3.X-venv).
      local uv_python=""
      uv_python="$(find_uv_python || true)"
      if [[ -n "$uv_python" && "$uv_python" != "$local_python" ]] &&
        "$uv_python" -m venv "$venv"; then
        local_python="$uv_python"
        echo "Entorno creado con el CPython de uv: $uv_python"
      else
        rm -rf "$venv"
        if [[ "$(distro_family)" == "debian" ]]; then
          local py_minor
          py_minor="$("$local_python" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
          echo "En Debian/Ubuntu falta el módulo venv del sistema; instala: sudo apt install python${py_minor:-3}-venv" >&2
        fi
        return 1
      fi
    fi
  fi
  if ! "$venv/bin/python" -m pip install --disable-pip-version-check --no-input --quiet \
    -r "$APP_DIR/requirements/local.txt"; then
    echo "Aviso: falló la instalación de las dependencias de los motores." >&2
    echo "Revisa la conexión y repite ./install.sh." >&2
    return 1
  fi

  local models_args=(--dest "$APP_DIR/models" --languages "$LANGUAGES")
  [[ -z "$ENGINES" ]] || models_args+=(--engines "$ENGINES")
  if [[ -n "$MODELS_SOURCE" ]]; then
    models_args+=(--source "$MODELS_SOURCE")
  fi
  if ! "$venv/bin/python" "$APP_DIR/src/seamless_driver/installers/models.py" "${models_args[@]}"; then
    echo "Aviso: no se pudieron instalar los modelos; repite ./install.sh para continuar." >&2
    return 1
  fi
  if [[ "$WITH_OPENVOICE" -eq 1 ]]; then
    local openvoice_args=(--dest "$APP_DIR/models" --languages "$LANGUAGES")
    [[ -z "$MODELS_SOURCE" ]] || openvoice_args+=(--source "$MODELS_SOURCE")
    if ! "$venv/bin/python" "$APP_DIR/src/seamless_driver/installers/openvoice.py" "${openvoice_args[@]}"; then
      echo "Aviso: no se pudo instalar OpenVoice; el resto funciona sin él." >&2
    fi
  fi
  echo "Motores locales listos: la app ya funciona sin conexión."
}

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

# Un daemon arrancado por la app (sin systemd) seguiría con el código anterior y
# ocuparía el puerto del servicio.
stop_running_daemon() {
  # La segunda ruta es la de instalaciones anteriores.
  local pattern="$APP_DIR/(src/seamless_driver/web/)?daemon.py"
  pkill -TERM -f "$pattern" 2>/dev/null || return 0
  for _ in {1..25}; do
    pgrep -f "$pattern" >/dev/null || return 0
    sleep 0.2
  done
}

echo "Instalando Seamless Driver en $APP_DIR…"
# Restos de la estructura anterior (todo en la raíz); venv/ y models/ se conservan.
for file in seamless_driver virtual_audio audio_bridge daemon desktop app local_pipeline local_worker \
  install_local_models xtts_pipeline xtts_worker install_xtts audio_io i18n gtk_combo gtk_tools; do
  rm -f "$APP_DIR/$file.py"
done
rm -rf "$APP_DIR/static" "$APP_DIR/src" "$APP_DIR/__pycache__"
rm -f "$APP_DIR/requirements-local.txt" "$APP_DIR/requirements-xtts.txt" "$APP_DIR/requirements/xtts.txt" "$APP_DIR/docs/SERVIDORES.md"
install -d "$APP_DIR/requirements" "$APP_DIR/assets"
if [[ "$NO_GUI" -eq 0 ]]; then
  install -d "$BIN_DIR" "$ICON_DIR" "$APPLICATIONS_DIR"
fi
while IFS= read -r -d '' file; do
  install -D -m 0644 "$SCRIPT_DIR/$file" "$APP_DIR/$file"
done < <(cd "$SCRIPT_DIR" && find src -type f ! -path '*/__pycache__/*' -print0)
install -m 0644 "$SCRIPT_DIR/requirements/"{local,openvoice,openvoice-source}.txt "$APP_DIR/requirements/"
install -m 0644 "$SCRIPT_DIR/assets/io.github.seamlessdriver.App.svg" "$SCRIPT_DIR/assets/seamless-driver.ico" "$APP_DIR/assets/"
install -m 0644 "$SCRIPT_DIR/README.md" "$APP_DIR/README.md"
if [[ "$NO_GUI" -eq 0 ]]; then
  install -m 0644 "$SCRIPT_DIR/assets/io.github.seamlessdriver.App.svg" "$ICON_FILE"
fi

# Si los motores locales fallan (Python, venv o descargas), el resto de la
# instalación continúa: la app, el lanzador y el servicio sirven de igual modo
# y se puede repetir ./install.sh más tarde para terminar.
RUNTIME_ISSUES=0
install_local_runtime || RUNTIME_ISSUES=1
if [[ -d "$APP_DIR/venv-xtts" ]]; then
  echo "XTTS ya no se usa; puedes recuperar su espacio borrando $APP_DIR/venv-xtts."
fi

if [[ "$NO_GUI" -eq 0 ]]; then
  cat > "$LAUNCHER" <<EOF
#!/usr/bin/env bash
exec "$PYTHON" "$APP_DIR/src/seamless_driver/desktop/app.py" "\$@"
EOF
  chmod 0755 "$LAUNCHER"

  render "$SCRIPT_DIR/packaging/seamless-driver.desktop.in" "$DESKTOP_FILE" "EXEC=$LAUNCHER"
  chmod 0644 "$DESKTOP_FILE"
fi

close_running_app
[[ "$NO_SYSTEMD" -eq 1 ]] || systemctl --user stop seamless-driver-daemon.service >/dev/null 2>&1 || true
stop_running_daemon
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

if [[ "$NO_GUI" -eq 0 ]] && command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPLICATIONS_DIR" >/dev/null 2>&1 || true
fi

mkdir -p "$STATE_HOME/seamless-driver"

if [[ "$NO_GUI" -eq 1 ]]; then
  cat <<EOF
Seamless Driver instalado (sin interfaz gráfica).

  Panel web:          http://127.0.0.1:${DAEMON_PORT}/
  Servicio local:     systemctl --user status seamless-driver-daemon.service
  CLI:                python3 $APP_DIR/src/seamless_driver/cli.py
  Datos:              $APP_DIR
  Motores y modelos:  $APP_DIR/venv y $APP_DIR/models
  Configuración:      $CONFIG_HOME/seamless-driver/config.json

En tu app de llamadas elige:
  Micrófono → Seamless Driver Mic
  Altavoz   → Seamless Driver Call
EOF
else
  cat <<EOF
Seamless Driver instalado.

  App de escritorio:  $LAUNCHER
  Menú de aplicaciones: Seamless Driver
  Servicio local:     http://127.0.0.1:${DAEMON_PORT}
  Datos:              $APP_DIR
  Motores y modelos:  $APP_DIR/venv y $APP_DIR/models
  Configuración:      $CONFIG_HOME/seamless-driver/config.json

Abre «Seamless Driver» desde el menú de aplicaciones o ejecuta:
  $LAUNCHER

Después, en tu app de llamadas elige:
  Micrófono → Seamless Driver Mic
  Altavoz   → Seamless Driver Call
EOF
fi

if [[ "$RUNTIME_ISSUES" -eq 1 ]]; then
  cat <<EOF

Instalación incompleta: no quedaron instalados los motores locales (mira los
avisos de arriba). La app, el lanzador y el servicio sí están instalados;
corrige el problema y repite ./install.sh para terminar de instalarlos.
EOF
  exit 1
fi
