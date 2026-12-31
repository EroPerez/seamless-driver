# Seamless Driver

[![Architecture diagram of eroperez/seamless-driver](https://gitdiagram.com/eroperez/seamless-driver/diagram.png)](https://gitdiagram.com/eroperez/seamless-driver?utm_source=readme&utm_medium=picture)

Aplicación para **Linux, Windows y macOS** que convierte tu equipo en un puente de
voz manos libres para llamadas remotas. Crea dispositivos virtuales de audio en
PipeWire/PulseAudio y traduce en ambos sentidos la conversación entre tú y la
persona remota. **Todo se procesa en el equipo, sin conexión**: Internet solo se
usa al instalar, para descargar los programas y los modelos.

- **Interfaz nativa** GTK4 + libadwaita en Linux y **interfaz web** igual a la nativa
  en los tres sistemas, en español e inglés ([cómo acceder a cada una](#interfaz)).
- **Micrófono virtual** `Seamless Driver Mic`: la app de llamadas recibe aquí tu
  voz traducida.
- **Altavoz virtual** `Seamless Driver Call`: la app de llamadas envía aquí la
  voz remota; el puente la captura y la traduce a tu oído.
- **Manos libres en ambos lados** con detección de voz (VAD). Si habláis a la
  vez, la traducción remota espera a que termines y no se pierde.
- **Subtítulos en vivo** en una ventana flotante compacta.
- Funciona con Zoom, Google Meet, Discord, navegadores y cualquier app que
  permita elegir micrófono y altavoz del sistema.

## Qué puedes hacer

| Capacidad | Para qué sirve | Dónde se activa | De serie |
|---|---|---|---|
| [Traducción por fragmentos](#streaming-en-el-puente-de-escritorio) | traduce en cada pausa, sin esperar a que acabe la intervención | Ajustes → Puente de audio y detección de voz | sí |
| [Modo simultáneo](#modo-simultáneo) | traduce mientras se habla, con subtítulos en vivo de lo que va oyendo | Ajustes → Puente de audio y detección de voz | no |
| [Mejorar lo que digo](#mejorar-lo-que-dices) | con el mismo idioma en los dos lados, corrige y reformula tus frases | Ajustes → Idiomas y voces | no |
| [Usar tu voz](#usar-tu-voz) | la otra persona oye la traducción con una imitación de tu voz (NeuTTS Mini) | Ajustes → Idiomas y voces | no |
| [Clonar una voz con OpenVoice](#clonar-una-voz-con-openvoice) | lee cualquier texto con tu voz, fuera de las llamadas | Menú ☰ → Archivos y voz | instalación aparte |
| [TinyASR](#tinyasr-para-equipos-con-poca-memoria) | reconoce la voz con bastante menos memoria, en 8 idiomas europeos | Ajustes → Motores | no |
| [Hex](#usar-los-modelos-de-hex) | reconoce la voz con los modelos que ya tengas en esa app | Ajustes → Motores | no |
| [Apagar el micrófono](#apagar-el-micrófono) | deja de captar tu voz sin cortar la llamada | botón en Llamada | — |
| [Ajustes óptimos con un agente (MCP)](#pedir-a-un-agente-los-ajustes-óptimos-mcp) | un agente mide tu equipo y propone la mejor configuración | terminal, en tu cliente MCP | se conecta aparte |

El modo simultáneo necesita Parakeet: con Hex o TinyASR elegidos, lo usa en su lugar; con Whisper, se
traduce por fragmentos. «Mejorar lo que digo» solo actúa si no hay que traducir.

## Motores

Se eligen en **Ajustes → Motores**:

| Paso | Motor | Idiomas | Tamaño |
|---|---|---|---|
| Voz a texto | **Parakeet v3** (por defecto) | 25 europeos | 630 MB |
| | **Whisper large-v3-turbo** | todos los de la app; admite vocabulario propio | 1,5 GB |
| | **TinyASR** (Telegram) | es, en, fr, de, it, pt, ru, uk; usa mucha menos memoria | 50 MB por paquete (es + en: 90 MB) |
| | **Whisper base** | todos los de la app, con menos precisión | 140 MB |
| | **Hex** (opcional, app aparte) | los del modelo que tengas en Hex | — |
| Traducción | **Opus-MT** (por defecto) | español ↔ inglés | 2 × 80 MB |
| | **Argos Translate** | todos; entre dos que no son inglés, pasa por el inglés | 80–270 MB por sentido |
| Texto a voz | **Piper** (por defecto) | todos menos el japonés, una voz por idioma | 20–80 MB por voz |
| | **NeuTTS Mini** | 9 (es, en, fr, de, it, pt, zh, ja, ko), varias voces; puede imitar la tuya | 120 MB |
| Mejora de la frase | **Qwen2.5 1.5B** (opcional) | español e inglés, sin traducir | 1,5 GB |

Si el motor elegido no admite un idioma, se usa otro que esté instalado. En
**Sistema → Motores locales** se ve cuáles están en uso.

Tiempo por turno con una frase de 4 s, medido en un equipo de 4 núcleos sin GPU:

| Voz a texto | Hasta empezar a oír la traducción |
|---|---|
| Parakeet v3 | 0,6 s |
| Whisper base | 0,9 s |
| Whisper large-v3-turbo | 3,8 s |

Por eso Parakeet es el motor por defecto. Whisper turbo conviene para idiomas no
europeos, para nombres y marcas (con **Vocabulario para Whisper**) o en equipos
más potentes.

### TinyASR, para equipos con poca memoria

[TinyASR](https://huggingface.co/TelegramMessenger/TinyASR) es el reconocedor que Telegram
usa en el móvil. Se elige en **Ajustes → Motores → Reconocimiento de voz**. Se descarga la
[exportación a ONNX de istupakov](https://huggingface.co/istupakov/tinyasr-onnx) en INT4.

Parakeet se equivoca bastante menos, así que sigue siendo el motor por defecto. Porcentaje
de palabras erróneas con voz humana (FLEURS, conjunto *dev*; 150 frases en español e
inglés y 100 en francés; 4 núcleos sin GPU):

| Motor | Español | Inglés | Francés | Español con ruido | Inglés con ruido |
|---|---|---|---|---|---|
| Parakeet v3 | 3,7 % | 5,3 % | 5,3 % | 4,9 % | sin medir |
| **TinyASR** | 6,5 % | 9,1 % | 10,1 % | 10,4 % | 17,0 % |
| Whisper base | 11,9 % | 9,9 % | sin medir | 28,3 % | sin medir |

El ruido es ruido blanco añadido a 10 dB. Con frases de 4 s, los dos tardan algo más de
0,2 s. En memoria, los paquetes de español e inglés ocupan unos 290 MB y Parakeet unos
870 MB.

El repositorio de Telegram declara licencia Apache 2.0; el de la exportación ONNX, GPL-3.0.
La app no redistribuye los modelos: los descarga al instalar, junto con su licencia.

### Usar los modelos de Hex

Si tienes [Hex](https://github.com/anomalyco/hex) instalado o abierto, puedes elegirlo
en **Ajustes → Motores → Reconocimiento de voz** y usar los modelos que ya hayas
descargado en él. Seamless Driver no los descarga.

- Si Hex está abierto se usa su API local; si está cerrado, se arranca solo su
  servicio de reconocimiento. El audio va por `127.0.0.1` y no sale del equipo.
- **Modelo de Hex** permite elegir otro distinto del que usas para dictar. Si no admite
  el idioma, se usa otro que lo admita.
- Si Hex falla o tarda demasiado, el turno se reconoce con otro motor instalado, el
  historial muestra el aviso y no se vuelve a intentar durante 30 segundos.
- El modo simultáneo sigue usando Parakeet, porque necesita el tiempo de cada palabra.
- Dictar con Hex durante una llamada puede retrasar la traducción: su dictado va antes.
- El vocabulario de Ajustes es solo para Whisper; Hex usa el suyo.

**Idiomas:** albanés, alemán, árabe, bengalí, búlgaro, catalán, checo, chino,
coreano, danés, eslovaco, esloveno, español, estonio, euskera, finés, francés,
griego, hebreo, hindi, húngaro, indonesio, inglés, italiano, japonés, letón,
lituano, neerlandés, noruego, persa, polaco, portugués, rumano, ruso, sueco,
turco, ucraniano y urdu. En las pruebas, la traducción fue más floja en urdu,
bengalí, persa, hindi, letón, albanés, euskera, danés y coreano.

## Windows y macOS

> Esta parte está cubierta por pruebas simuladas, pero **todavía no se ha probado
> en un equipo real** con Windows o macOS.

La app no puede crear dispositivos virtuales en estos sistemas: hay que instalar
dos cables de audio una vez.

| | Cables | Micrófono en la app de llamadas | Altavoz en la app de llamadas |
|---|---|---|---|
| Windows | [VB-CABLE y VB-CABLE A+B](https://vb-audio.com/Cable/) (o Voicemeeter) | `CABLE Output` | `CABLE-B Input` (o `CABLE-A Input`) |
| macOS | `brew install blackhole-2ch blackhole-16ch` | `BlackHole 2ch` | `BlackHole 16ch` |

### Instalar en Windows

1. Instala Python 3.12 (también valen 3.11 y 3.13). En PowerShell:

   ```powershell
   winget install Python.Python.3.12
   ```

2. Descarga el proyecto en una carpeta donde vaya a quedarse, por ejemplo con
   `git clone https://github.com/EroPerez/seamless-driver.git` o con **Code →
   Download ZIP** en GitHub (descomprímelo antes de seguir).
3. Haz doble clic en **`install_windows.bat`**. No necesita administrador. Crea
   el entorno, descarga las dependencias y los modelos, y pone el icono
   **Seamless Driver** en el escritorio y en el menú Inicio. Si Windows muestra
   «Windows protegió su PC», elige **Más información → Ejecutar de todas formas**.
   Para instalar más idiomas:

   ```bat
   install_windows.bat --languages spa,eng,fra
   ```

4. Instala como administrador [VB-CABLE y VB-CABLE A+B](https://vb-audio.com/Cable/)
   y reinicia Windows.
5. Abre **Seamless Driver** con el icono. Arranca el servicio y abre la web en
   <http://127.0.0.1:8766/>. La ventana de terminal queda minimizada; al cerrarla
   se detiene el servicio.
6. En Zoom, Meet o Discord elige **Micrófono** → `CABLE Output` y **Altavoz** →
   `CABLE-B Input` (o `CABLE-A Input`). En la app pulsa **Iniciar puente**.

Para actualizar, cierra la ventana de terminal, trae la versión nueva y vuelve a
ejecutar `install_windows.bat`. Para desinstalar, borra los dos accesos directos
y la carpeta del proyecto; la configuración queda en
`%USERPROFILE%\.config\seamless-driver`.

### Instalar en macOS

Con Python 3.11–3.13, desde esta carpeta:

```sh
python3 src/seamless_driver/installers/portable.py --languages spa,eng
```

Crea `venv/`, `models/`, el lanzador `seamless-driver.command` y el icono
**Seamless Driver** en `~/Applications` y en el escritorio. Al hacer clic abre una
ventana de terminal, arranca el servicio y abre la web; permite el acceso al
micrófono cuando lo pida. Si mueves la carpeta, repite la instalación.

No selecciones un cable virtual como dispositivo predeterminado del sistema. Si
los cables tienen otros nombres, indícalos en `config.json` con
`virtual_mic_device` (salida donde el puente reproduce tu voz traducida) y
`call_capture_device` (entrada por la que llega la llamada).

## Idioma y selectores

La interfaz (GTK y web) está en español e inglés. Por defecto sigue el idioma del
sistema; se puede fijar en **Ajustes → Interfaz** (`ui_language`: `auto`, `es`,
`en`). Los textos y los iconos de ambas versiones están en `src/seamless_driver/i18n.py`. Los mensajes
de error que genera el servicio siguen en español.

Los selectores abren una lista con todas las opciones y la actual
marcada; las listas largas, como los idiomas, incluyen un buscador por nombre o
código. La web usa la misma lista.

## Si habláis a la vez

Está en **Ajustes → Puente de audio y detección de voz → Si habláis a la vez**,
tanto en la app GTK como en la web. El ajuste `overlap` decide qué ocurre con la
traducción del interlocutor:

| Valor | Efecto |
|---|---|
| `wait` (por defecto) | se pausa mientras hablas y continúa después; no se pierde nada |
| `mix` | suena aunque estés hablando |
| `interrupt` | se corta y se descarta todo lo pendiente |

Con `wait`, la pausa dura 20 s como máximo, para que un ruido continuo en tu
micrófono no deje muda la llamada. Usa auriculares: con altavoces, el micrófono
oye la traducción y la pausa una y otra vez.

## Requisitos (Linux)

- Linux con PipeWire (probado en Fedora 45 Workstation con GNOME/Wayland) y
  `pactl`, `parec`, `paplay` del paquete `pulseaudio-utils`.
- Python 3 con `python3-gobject`, GTK4 y libadwaita.
- Python 3.12 con `venv` para el motor local (también se admiten 3.11/3.13);
  si no hay ninguno disponible, `install.sh` descarga un CPython 3.12 privado
  con `uv` (instalación en el directorio del usuario, sin root).
- Unos 6 GB de disco con todos los motores (español e inglés), y 4 GB de memoria
  libres si los usas a la vez.

En Fedora:

```sh
sudo dnf install pipewire pipewire-pulseaudio pulseaudio-utils \
  python3-gobject gtk4 libadwaita python3.12
```

En Debian/Ubuntu (ajusta la versión de Python a la de tu distribución):

```sh
sudo apt install pipewire pipewire-pulse pulseaudio-utils \
  python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 python3.12 python3.12-venv
```

En Arch Linux:

```sh
sudo pacman -S --needed pipewire pipewire-pulse libpulse \
  python-gobject gtk4 libadwaita
```

En otras distribuciones, `install.sh` te indica los paquetes equivalentes cuando
falta alguno. Si tu Python 3.11–3.13 está en otra ruta, indícalo con
`SEAMLESS_DRIVER_LOCAL_PYTHON=/ruta/al/python`.

## Instalación

Descargando la [versión 3.3.0](https://github.com/EroPerez/seamless-driver/releases/tag/v3.3.0)
con `curl`, sin `git`:

```sh
curl -fL https://github.com/EroPerez/seamless-driver/archive/refs/tags/v3.3.0.tar.gz | tar xz
cd seamless-driver-3.3.0
./install.sh
```

Instala antes los paquetes de «Requisitos (Linux)». La carpeta descargada se
puede borrar después; para desinstalar, vuelve a descargarla y ejecuta
`./uninstall.sh`. Para actualizar, repite los tres comandos con la
[última versión](https://github.com/EroPerez/seamless-driver/releases/latest).

Desde este directorio, sin necesidad de root:

```sh
./install.sh
```

El instalador copia la app, el icono y el lanzador para el usuario actual, crea
un entorno Python privado y descarga los modelos. Por defecto instala todos los
motores para español e inglés: unos **4,6 GB**. Se puede elegir:

```sh
./install.sh --languages spa,eng,fra,deu            # más idiomas
./install.sh --engines parakeet,opus,piper          # lo básico: unos 0,9 GB
./install.sh --engines tinyasr,opus,piper           # equipos con poca memoria (sin modo simultáneo)
```

Lo que ya está instalado no se vuelve a descargar, así que repetir la orden sirve
para añadir idiomas o reparar. Las descargas tienen versión y SHA-256 fijos. Los
modelos Opus se convierten en el propio equipo.

Otras opciones:

- `--models-source /ruta/a/modelos` copia los modelos de otra instalación.
- `--skip-models` actualiza solo la app.
- `--no-gui` para equipos sin entorno gráfico: omite la app GTK, el lanzador y
  el `.desktop`, y deja el servicio local, el panel web y la CLI (ver
  [Uso sin la app de escritorio](#uso-sin-la-app-de-escritorio)).
- `--with-openvoice` añade la [clonación con OpenVoice](#clonar-una-voz-con-openvoice). En
  Windows y macOS, la misma opción vale para `install_windows.bat` y `portable.py`.
- `SEAMLESS_DRIVER_LOCAL_PYTHON` elige el intérprete para crear el entorno.

### NeuTTS Mini

Sus autores piden aceptar unas condiciones antes de descargarlo. Si no lo haces,
el resto se instala igual:

1. Entra en <https://huggingface.co/neuphonic/neutts-mini-1> y acéptalas.
2. Crea una clave de lectura en <https://huggingface.co/settings/tokens>.
3. Repite la instalación con ella: `HF_TOKEN=tu_clave ./install.sh`

Su licencia limita el uso comercial a empresas con menos de un millón de dólares
de ingresos al año. La biblioteca envía estadísticas de uso por defecto; la app
las desactiva.

### Archivos instalados

| Ruta | Contenido |
|---|---|
| `~/.local/share/seamless-driver/` | código de la app (`src/`) y recursos |
| `~/.local/share/seamless-driver/venv/` | dependencias privadas de inferencia |
| `~/.local/share/seamless-driver/models/` | modelos y sus licencias |
| `~/.local/bin/seamless-driver` | lanzador de la app de escritorio |
| `~/.local/share/applications/seamless-driver.desktop` | entrada en el menú de aplicaciones |
| `~/.local/share/icons/hicolor/scalable/apps/io.github.seamlessdriver.App.svg` | icono |
| `~/.config/systemd/user/seamless-driver-daemon.service` | servicio local de usuario |
| `~/.config/seamless-driver/config.json` | configuración y preferencias |

Si el servicio de usuario de systemd no está disponible (contenedores, pruebas),
usa `./install.sh --no-systemd`: la app arrancará el servicio local por su cuenta
al abrirse.

Para desinstalar:

```sh
./uninstall.sh          # conserva la configuración
./uninstall.sh --purge  # borra también ~/.config/seamless-driver
```

La desinstalación detiene el puente, descarga los dispositivos virtuales de
PipeWire y elimina los archivos instalados.

## Uso en una llamada

1. Abre **Seamless Driver** desde el menú de aplicaciones o ejecutando
   `~/.local/bin/seamless-driver`. La app arranca el servicio local si hace falta.
2. En la pestaña **Llamada**, comprueba que la píldora de estado indica
   `Listo`. En **Sistema** puedes ver los motores e idiomas instalados.
3. Pulsa **Iniciar puente**. Se crean los dispositivos virtuales:
   - **Micrófono**: `Seamless Driver Mic`
   - **Altavoz / salida**: `Seamless Driver Call`
   (nombres internos: `seamless_driver_mic` y `seamless_driver_call`).
4. En Zoom, Meet, Discord, el navegador o tu app de llamadas elige:
   - **Micrófono** → `Seamless Driver Mic`
   - **Altavoz / salida de audio** → `Seamless Driver Call`
5. En **Ajustes → Puente de audio y detección de voz** elige tu micrófono
   físico y tus auriculares o altavoz reales. El puente captura tu micrófono
   físico, traduce tu voz y la inyecta en `Seamless Driver Mic`; captura la voz
   remota de `Seamless Driver Call` y reproduce su traducción en tu salida
   física.
6. Habla con naturalidad. El VAD de cada lado cierra la frase tras el silencio
   configurado y envía el turno a traducir. Puedes minimizar la ventana
   principal; el puente sigue activo.
7. Si los subtítulos están activados, se abre una **ventana flotante de
   subtítulos** con la última frase original y su traducción.

Consejos:

- Usa auriculares para evitar que la salida física vuelva a entrar por tu
  micrófono.
- Si hablas mientras suena la traducción de la persona remota, se pausa y
  continúa cuando terminas (ver «Si habláis a la vez»).
- El umbral VAD se ajusta en **Ajustes** si tu micrófono es muy sensible o
  capta demasiado ruido de fondo.

### Nota sobre GNOME Wayland

En GNOME Wayland el compositor decide qué ventana queda por encima de las
demás y no existe una forma estándar de forzar «siempre encima» desde la app.
La ventana flotante de subtítulos permanece abierta y se actualiza durante la
llamada; si tu escritorio ofrece «Siempre encima» en el menú de la ventana,
actívalo para mantenerla visible sobre la app de llamadas. En X11 funciona el
comportamiento habitual del gestor de ventanas.

## Interfaz

Seamless Driver tiene **dos interfaces equivalentes**: las mismas pantallas (más
abajo) en una app nativa y en una página web; ambas hablan con el mismo servicio
local.

- **Interfaz gráfica — GTK4 + libadwaita (Linux)**: ábrela desde el menú de
  aplicaciones («Seamless Driver») o ejecutando `seamless-driver` (lanzador
  instalado en `~/.local/bin`).
- **Versión web — cualquier navegador (Linux, Windows y macOS)**: la sirve el
  servicio local en <http://127.0.0.1:8766/>. En Linux ya queda disponible al
  instalar (servicio de usuario de systemd); si no, o en Windows y macOS —donde
  es la única interfaz— arranca el daemon con
  `python3 src/seamless_driver/web/daemon.py --open`. En una máquina remota,
  abre primero un túnel (`ssh -L 8766:127.0.0.1:8766 usuario@host`) y ábrela en
  tu navegador local. Sin entorno gráfico, `./install.sh --no-gui` deja solo la
  versión web y la CLI ([Uso sin la app de escritorio](#uso-sin-la-app-de-escritorio)).

Las pantallas son idénticas en las dos:

- **Llamada**: estado del servicio y de los motores, botones para iniciar o detener el
  puente y para apagar tu micrófono, guía de dispositivos virtuales, medidores de nivel y estado de los
  lados A (tú) y B (persona remota), latencia de cada lado e historial de
  turnos.
- **Subtítulos**: vista grande de la última frase original y traducida, y
  activador de la ventana flotante. Cerrar la ventana flotante la oculta y
  desactiva el interruptor.
- **Sistema**: información del servicio local, estado de los dispositivos
  virtuales de PipeWire, motores e idiomas instalados y lista de
  micrófonos y salidas físicas detectados.
- **Menú ☰**: conversación en este equipo, traducir texto, y archivos y voz, donde también
  se lee un texto con tu voz mediante OpenVoice (`desktop/tools.py`).
- **Ajustes**: motores y modelo de Hex, vocabulario, idiomas y voces, mejora de tus frases,
  grabación de referencia, dispositivos físicos, modo simultáneo, parámetros VAD y subtítulos. Los
  cambios se guardan automáticamente; los de dispositivos y VAD se aplican al
  reiniciar el puente.

## Arquitectura

```
micrófono físico ──► VAD lado A ──► motores locales ──► voz traducida
                                                      │
                                                      ▼
                             sink virtual seamless_driver_mic_sink
                                                      │ (remap-source)
                                                      ▼
                                      Seamless Driver Mic (llamada)

app de llamadas ──► altavoz virtual Seamless Driver Call
                              │ (monitor)
                              ▼
                    VAD lado B ──► motores locales ──► voz traducida
                                                      │
                                                      ▼
                                      auriculares / altavoz físico
```

## Estructura del proyecto

```
src/seamless_driver/
  cli.py       línea de comandos
  core/        config.py     configuración e idiomas
  audio/       bridge.py     puente de la llamada: VAD, traducción y reproducción
               devices.py    dispositivos virtuales y físicos
               capture.py    captura y reproducción en cada sistema
  engines/     catalog.py    motores, idiomas y voces
               models.json   modelos con versión y SHA-256
               hex.py        conexión con la app Hex, si está
               local.py      elige los motores y habla con el proceso que los ejecuta
               local_worker.py  proceso que carga los modelos (entorno privado)
               openvoice.py  clonación con OpenVoice: rutas, idiomas y cliente
               voice_cloner.py  proceso de OpenVoice (venv-openvoice)
  web/         daemon.py     servicio local en 127.0.0.1:8766
               server.py     rutas HTTP de las herramientas
               static/       interfaz web
  mcp/         server.py     servidor MCP para agentes
               tools.py      herramientas: consultar, grabar, medir y aplicar
               bench.py      medida de una combinación con el puente real
  desktop/     app.py        app GTK4 + libadwaita
               tools.py      conversación, texto y archivos de voz
               combo.py      fila con lista desplegable y buscador
  installers/  descarga de modelos e instalación en Windows y macOS
  i18n.py      textos en inglés e iconos, para las dos interfaces
  paths.py     rutas del proyecto
assets/        iconos
packaging/     plantillas del lanzador y del servicio
requirements/  dependencias de Python
tests/         pruebas
```

Los detalles de cada turno se conservan en el historial (texto original,
traducción, latencia, motores usados, avisos y errores). El puente se reinicia solo
si PipeWire recrea o pierde dispositivos, y las operaciones sobre dispositivos
virtuales están serializadas para evitar módulos duplicados.

## Configuración

La configuración se guarda en `~/.config/seamless-driver/config.json` (o en la
ruta indicada con `--config` o la variable `SEAMLESS_DRIVER_CONFIG`). Los ajustes
de servidores de versiones anteriores se ignoran.

| Clave | Por defecto | Uso |
|---|---|---|
| `asr_engine` | `parakeet` | `parakeet`, `whisper-turbo`, `tinyasr`, `whisper-base` o `hex` |
| `hex_model` | vacío | modelo de Hex (vacío = el elegido en Hex) |
| `mt_engine` | `opus` | `opus` o `argos` |
| `tts_engine` | `piper` | `piper` o `neutts` |
| `vocabulary` | vacío | nombres y marcas para Whisper, separados por comas |
| `language_a` / `language_b` | `spa` / `eng` | idiomas de los lados A (tú) y B (persona remota) |
| `voice_a` / `voice_b` | vacío | voz de NeuTTS Mini para lo que oye cada lado (vacío = la del idioma) |
| `improve` | `false` | con el mismo idioma en los dos lados, corrige y reformula lo que dices |
| `voice_clone` | `false` | usar tu voz en lo que oye la persona remota |
| `voice_reference` / `voice_transcript` | vacío | WAV con tu voz y su texto exacto |
| `openvoice_checkpoints` | vacío | carpeta `checkpoints_v2` de OpenVoice (vacío = la que descarga el instalador) |
| `streaming` | `true` | puente de escritorio por fragmentos con salida PCM persistente |
| `simultaneous` | `false` | traduce mientras se habla; tiene prioridad sobre `streaming` y necesita Parakeet |
| `stream_chunk_ms` | `4000` | máximo por fragmento continuo (1500–10000 ms) |
| `stream_silence_ms` | `400` | pausa que cierra un fragmento (200–1000 ms) |
| `subtitles` | `true` | mostrar el texto de cada turno |
| `vad_threshold` | `0.018` | RMS mínimo para detectar tu voz (0,001–0,5) |
| `remote_vad_threshold` | `0.012` | RMS mínimo para detectar la voz remota (0,001–0,5) |
| `physical_mic` | vacío | nombre interno del micrófono físico (vacío = predeterminado) |
| `physical_output` | vacío | nombre interno de la salida física (vacío = predeterminada) |
| `overlap` | `wait` | `wait`, `mix` o `interrupt` al hablar a la vez |
| `virtual_mic_device` / `call_capture_device` | vacío | cables virtuales en Windows y macOS (vacío = detectar) |
| `silence_ms` | `700` | silencio para cerrar una frase (200–5000 ms) |
| `min_utterance_ms` | `350` | duración mínima de voz válida |
| `max_utterance_ms` | `12000` | duración máxima por turno antes de cortar |
| `auto_turn` | `true` | alternar el turno tras cada respuesta (app web) |
| `input_device` / `output_device` | vacío | `deviceId` del navegador (app web) |

### Actualizar la app

Cerrar la ventana solo la oculta. Para salir del todo usa **Menú → Salir de la
interfaz** o `Ctrl+Q`. `install.sh` y `uninstall.sh` cierran la ventana que esté
abierta; después de instalar, vuelve a abrir la app.

Al pasar de la 3.2.0 a la 3.3.0 no uses `--skip-models`: hay que actualizar las
dependencias y descargar TinyASR. Opus-MT se descarga y convierte otra vez (unos
290 MB por sentido), porque sus autores cambiaron la licencia de esos archivos.

## API local del servicio

El servicio local escucha en `127.0.0.1:8766` y nunca se expone fuera del
equipo. La app de escritorio usa estos endpoints JSON:

| Método y ruta | Descripción |
|---|---|
| `GET /api/state` | estado completo: daemon, configuración, puente, dispositivos y virtuales |
| `GET /api/config` | configuración actual |
| `PUT /api/config` | valida, guarda y devuelve la configuración |
| `GET /api/devices` | micrófonos y salidas físicas detectados |
| `POST /api/devices/refresh` | recrea/comprueba dispositivos virtuales y actualiza la lista |
| `GET /api/catalog` | motores, idiomas y voces, con lo que está instalado |
| `GET /api/hex/models` | modelos descargados en Hex |
| `GET /api/version` | versión y estado básico del servicio |
| `GET /` | interfaz web (`src/seamless_driver/web/static/index.html`) |
| `POST /api/voice-reference` | guarda el WAV de referencia y devuelve su ruta y su texto |
| `POST /api/bridge/start` | inicia el puente manos libres |
| `POST /api/bridge/stop` | detiene el puente |
| `POST /api/bridge/restart` | reinicia el puente |
| `POST /api/bridge/mute` · `unmute` | apaga o enciende tu micrófono |
| `POST /api/voice-test` | WAV de prueba con tu voz en el idioma remoto |
| `POST /api/turns/clear` | limpia el historial de turnos |
| `POST /api/translate` | traduce `text` de `source_lang` a `target_lang` |
| `POST /api/tts` | devuelve un WAV con `text` leído en `target_lang` |
| `POST /api/voice-clone` | WAV con `text` leído en `target_lang` con la voz de referencia, a `speed` (0,5–2), con OpenVoice |
| `POST /api/asr?language=` | transcribe el audio del cuerpo |
| `POST /api/s2st?source_lang=&target_lang=` | traduce el audio del cuerpo: texto y audio en base64 |

Los errores se devuelven como `{"error": "...", "code": "..."}`. El puerto se
puede cambiar con `--port` o con `SEAMLESS_DRIVER_DAEMON_PORT` (la app usa la
misma variable).

## Uso sin la app de escritorio

Con `./install.sh --no-gui` queda instalado solo el servicio local (más la CLI y
los motores), sin la app GTK, el lanzador ni el `.desktop`: útil en servidores o
equipos sin entorno gráfico.

### Interfaz web

`src/seamless_driver/web/static/index.html` es la única página. Reproduce la app de escritorio (Llamada,
Subtítulos, Sistema y Ajustes) y la sirve el propio servicio:

```sh
python3 src/seamless_driver/web/daemon.py --open
```

Abre <http://127.0.0.1:8766/>. El menú ☰ añade las herramientas: conversar entre
dos lados con el micrófono, traducir texto, transcribir o traducir audios y
convertir texto en voz. La app GTK tiene las
mismas en su menú ☰; allí la conversación usa el micrófono y la salida elegidos
en Ajustes, y no se puede iniciar con el puente de llamadas en marcha.

### Línea de comandos

```sh
python3 src/seamless_driver/cli.py status
python3 src/seamless_driver/cli.py translate "Buenos días" --from spa --to eng
python3 src/seamless_driver/cli.py transcribe turno.wav --lang spa
python3 src/seamless_driver/cli.py speak "Hola a todos" --lang spa -o hola.wav
python3 src/seamless_driver/cli.py clone "Hola a todos" --reference mi-voz.wav --lang spa -o clon.wav
python3 src/seamless_driver/cli.py speech turno.wav --from spa --to eng -o traduccion.wav
python3 src/seamless_driver/cli.py config mt_engine=argos language_b=fra
```

El servicio local también se puede ejecutar a mano:

```sh
python3 src/seamless_driver/web/daemon.py --port 8766 --config ~/.config/seamless-driver/config.json
python3 src/seamless_driver/web/daemon.py --teardown-audio   # descarga los dispositivos virtuales
```

## Pedir a un agente los ajustes óptimos (MCP)

La app incluye un servidor [MCP](https://modelcontextprotocol.io) para que un agente, como
Claude Code, mida tu equipo y encuentre los mejores ajustes. En Linux, con la app instalada:

```sh
claude mcp add --scope user seamless-driver -- \
  python3 ~/.local/share/seamless-driver/src/seamless_driver/mcp/server.py
```

En Windows y macOS usa el Python de la carpeta del proyecto (`venv\Scripts\python.exe` o
`venv/bin/python`) y la ruta completa de `src/seamless_driver/mcp/server.py`. Otros clientes
MCP necesitan esa misma orden, por entrada y salida estándar.

Después, con el puente detenido, abre el agente y escribe algo como «encuentra los ajustes óptimos de Seamless Driver;
prefiero rapidez», o usa `/mcp__seamless-driver__optimizar` en Claude Code.

| Herramienta | Qué hace |
|---|---|
| `get_status` | equipo, motores que se pueden usar, ajustes actuales y muestras de voz |
| `get_call_stats` | retardos, avisos y errores de los últimos turnos de la llamada |
| `record_sample` | graba tu micrófono mientras lees un texto, y propone un umbral de voz |
| `measure` | prueba una combinación de ajustes sin guardarla |
| `apply_settings` | guarda los ajustes que aceptes y devuelve los anteriores para deshacerlo |

- **Qué mide:** la espera hasta la primera voz traducida, lo que tarda en acabar, los cortes,
  el error de reconocimiento y, en Linux, el procesador y la memoria. La grabación pasa por el mismo puente
  que una llamada, a velocidad normal: cada medida tarda unos 15 segundos, más la carga de los motores.
- **Tu voz:** sin una muestra tuya se usa una voz sintética, muy limpia, que reconoce bien
  cualquier motor. Graba la muestra para que el resultado valga para tu micrófono. Se guarda en
  `~/.config/seamless-driver/tuning/`.
- **Durante una llamada** no se puede medir ni grabar.
- **Privacidad:** el audio no sale del equipo, y las herramientas no devuelven lo que se dijo en
  las llamadas ni en tu muestra. El agente sí recibe los ajustes (incluido el vocabulario), las medidas y los textos de
  la voz sintética; si usa un modelo en Internet, esos datos van a su proveedor.
- **Lo que no puede cambiar:** idiomas, dispositivos de audio y rutas de archivos.
- **La calidad de la traducción no se mide:** el agente la juzga leyendo el texto.

## Streaming en el puente de escritorio

En **Ajustes → Puente de audio y detección de voz** está activada la traducción
por fragmentos. Se envía audio tras 400 ms de pausa. Si la voz continúa, a partir
de 4 segundos se corta en la primera pausa breve; si no la hay, a los 6 segundos,
en el punto más silencioso. Solo se traduce lo que ya forma una frase o cláusula;
el resto espera al siguiente fragmento para no perder el contexto. Captura, inferencia y reproducción se solapan.
Los cambios requieren reiniciar el puente. Desactivar esta opción restaura
los límites de frase tradicionales.

- **Modelos:** se cargan al iniciar el puente. Piper entrega cada oración en
  cuanto está lista; NeuTTS Mini, fragmentos más pequeños.
- **Salida:** `pacat` mantiene una conexión PCM por lado, sin escribir archivos
  temporales; reinicia la conexión si cambia la frecuencia de voz o se interrumpe.
- **Turnos:** cada lado tiene su propio hilo y cola de traducción. Qué pasa al
  hablar a la vez lo decide `overlap`.
- **Continuidad:** los trozos de voz se reproducen seguidos, con 0,2 s entregados por
  adelantado. Si quedan más de 2 s por sonar, Piper habla hasta un 20 % más deprisa.
- **Saturación:** las colas admiten 32 fragmentos de inferencia por lado y 256
  de salida. Si el motor no sigue el ritmo se acumula retraso, y solo al llenarse
  se omiten fragmentos con aviso.

El historial indica el tiempo desde el cierre del fragmento hasta el primer
audio **encolado**; no mide el instante físicamente audible ni incluye la
captura o el silencio anterior. El reconocimiento trabaja con fragmentos completos,
sin hipótesis parciales revisables. Si prima la calidad, aumenta la duración máxima
del fragmento. La app web conserva su flujo por turnos.

## Modo simultáneo

**Ajustes → Puente de audio y detección de voz → Modo simultáneo** traduce mientras
se habla, sin esperar a que acabe la frase, y muestra en el historial y en los
subtítulos lo que va oyendo. Está desactivado de serie; reinicia el puente al cambiarlo.

- **Cómo decide:** cada 0,6 s vuelve a reconocer la frase abierta. Pronuncia lo que
  dos lecturas y dos traducciones seguidas dan por igual, en grupos de al menos tres palabras.
- **Lo ya dicho no se corrige:** si la frase cambia de rumbo, la traducción sigue
  desde ahí y puede sonar menos natural que por fragmentos.
- **Requisitos:** necesita Parakeet y un idioma que admita. Si un lado no lo cumple,
  ese lado se traduce por fragmentos y el historial lo avisa.
- **Procesador:** usa bastante más que los otros modos. Si el equipo no da abasto,
  el historial lo avisa.
- **Pausas:** «Pausa entre fragmentos» decide cuándo acaba una intervención. La
  duración máxima del fragmento no se aplica.

Desde que se empieza a hablar hasta la primera voz traducida, en 4 núcleos sin GPU:

| Audio | Por fragmentos | Simultáneo |
|---|---|---|
| Voz sintética, español → inglés | 6,7 s | 3,5 s |
| Voz sintética, inglés → español | 6,6 s | 2,8 s |
| Grabación real, español → inglés | 8,0 s | 5,7 s |
| La misma, con los dos lados hablando a la vez | 7,9 s | 6,4 s |

## Mejorar lo que dices

Con el mismo idioma en los dos lados (español o inglés) no hay nada que traducir. Si
activas **Ajustes → Idiomas y voces → Mejorar lo que digo**, la app corrige la
gramática, quita muletillas y reformula la frase antes de decirla. El historial
muestra lo que dijiste y lo que se dijo.

- **Solo cambia lo que dices tú**, no lo que dice la persona remota.
- **Necesita la frase entera:** la voz mejorada empieza cuando la terminas. Con el
  modo simultáneo reconoce el final de cada frase sin esperar a que hagas una pausa.
- **Modelo:** Qwen2.5 1.5B (Apache 2.0), en este equipo y sin conexión. Ocupa
  1,5 GB y otro tanto de memoria. Se instala repitiendo la instalación; para no
  instalarlo, quita `qwen` de `--engines`.
- **Puede equivocarse:** es un modelo pequeño y a veces cambia un matiz («esperamos
  tener» por «tendremos»). Si la respuesta añade cifras, contesta a la pregunta o
  tiene una longitud sospechosa, se dice tu frase original sin las muletillas.

## Apagar el micrófono

El botón **Apagar micrófono** de **Llamada** deja de capturar tu voz sin detener el
puente: sigues oyendo la traducción de la otra persona. Lo que dijiste antes de
pulsarlo se traduce. El estado se conserva hasta que lo enciendas o se reinicie el
servicio.

## Usar tu voz

Con NeuTTS Mini instalado, activa **Ajustes → Idiomas y voces → Usar mi voz al
traducir hacia la llamada** y elige un WAV de 3 a 20 segundos (mejor, de 5 a 8)
en tu idioma y sin ruido. La app rellena el texto de la grabación: corrígelo si
tiene errores, porque debe coincidir con lo que dices.

En **Probar mi voz**, pulsa **Escuchar** para oír cómo suena. En **Llamada**, el panel «Tú» indica si
se está usando y, si no, por qué.

Solo la oye la persona remota, funciona entre los 9 idiomas de NeuTTS Mini y es
una imitación de tu timbre, no una copia exacta. Si algo falla antes de empezar a
sonar, el turno continúa con la voz normal. La grabación no sale del equipo. Usa
solo tu propia voz o la de alguien que te haya dado permiso.

## Clonar una voz con OpenVoice

Lee cualquier texto con el timbre de una grabación, usando OpenVoice V2 y MeloTTS en
la CPU y sin conexión. Es opcional y va aparte de las llamadas, que siguen usando
NeuTTS Mini. Se instala con:

```sh
./install.sh --with-openvoice   # unos 5 GB más con español e inglés
```

Crea el entorno `venv-openvoice/`, separado porque sus dependencias chocan con las de
los demás motores. Después elige tu grabación en **Ajustes → Grabación de referencia** y
activa **Leer con mi voz (OpenVoice)** en **Menú → Archivos y voz → Texto → voz**. También
se puede usar desde la terminal o con la API, que toma la misma grabación:

```sh
python3 src/seamless_driver/cli.py clone "Hola a todos" --reference mi-voz.mp3 --lang spa -o clon.wav

curl -X POST http://127.0.0.1:8766/api/voice-clone -H 'Content-Type: application/json' \
  -d '{"text": "Hola a todos", "target_lang": "spa", "speed": 1.0}' -o clon.wav
```

- **Grabación:** WAV o MP3 con más de 5 segundos de voz, sin contar los silencios. No
  hace falta su texto. El timbre extraído se guarda en `~/.config/seamless-driver/voices/`
  y no se vuelve a calcular mientras el archivo sea el mismo.
- **Idiomas:** español, inglés, francés, chino y japonés. El acento es el de la voz base
  de MeloTTS; solo se copia el timbre. Los demás idiomas dan un error.
- **Memoria:** los modelos quedan cargados hasta que se detiene el servicio: unos 2 GB
  con un idioma y 3 GB con español e inglés.
- **Marca de agua:** OpenVoice puede ocultar una marca inaudible en el audio; aquí está
  desactivada, porque exige descargar otro modelo.
- **Licencia:** OpenVoice y MeloTTS son MIT, también para uso comercial.

Comparación en 4 núcleos sin GPU, con tres voces y una frase de 4 a 6 segundos:

| | OpenVoice V2 | NeuTTS Mini |
|---|---|---|
| Tiempo hasta el primer sonido | 1,7–3,3 s | menos de 0,1 s |
| Parecido con la voz original (Resemblyzer; 1 = idéntica) | 0,71–0,77 | 0,77–0,86 |
| Parecido entre dos personas distintas | 0,50–0,58 | 0,50–0,58 |

Por eso las llamadas usan NeuTTS Mini. OpenVoice conviene si no aceptas las condiciones
de NeuTTS Mini o su licencia no te sirve. Usa solo tu voz o la de alguien que te haya
dado permiso.

## Pruebas

Para probar a mano Hex y OpenVoice, sigue [esta guía](docs/probar-hex-y-openvoice.md).

```sh
python3 -m unittest discover -s tests -v
```

Usan un motor simulado: no necesitan los modelos ni tocan el audio del sistema.
