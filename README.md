# Seamless Driver

Aplicación para **Linux, Windows y macOS** que convierte tu equipo en un puente de
voz manos libres para llamadas remotas. Crea dispositivos virtuales de audio en
PipeWire/PulseAudio y traduce en ambos sentidos la conversación entre tú y la
persona remota con **Whisper base + Opus-MT + Piper**, instalados en el equipo.
**SeamlessM4T** sigue disponible como ruta seleccionable y respaldo.

- **Interfaz nativa** GTK4 + libadwaita en Linux y **interfaz web** igual a la nativa
  en los tres sistemas, en español.
- **Micrófono virtual** `Seamless Driver Mic`: la app de llamadas recibe aquí tu
  voz traducida.
- **Altavoz virtual** `Seamless Driver Call`: la app de llamadas envía aquí la
  voz remota; el puente la captura y la traduce a tu oído.
- **Manos libres en ambos lados** con detección de voz (VAD). Si habláis a la
  vez, la traducción remota espera a que termines y no se pierde.
- **Subtítulos en vivo** en una ventana flotante compacta.
- Funciona con Zoom, Google Meet, Discord, navegadores y cualquier app que
  permita elegir micrófono y altavoz del sistema.

El modo rápido funciona sin conexión para **español ↔ inglés**. Con respaldo
activo, un error local o un idioma no cubierto envía el turno al servidor
SeamlessM4T indicado en **Ajustes** (por defecto `http://127.0.0.1:8081`).
La app también comprueba su estado. Durante la instalación se descargan
dependencias desde PyPI y modelos desde Hugging Face y Tatoeba.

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
   Para usar solo servidores de voz, sin modelos locales:

   ```bat
   install_windows.bat --skip-local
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
python3 src/seamless_driver/installers/portable.py          # --skip-local para usar solo servidores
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

En la app GTK los selectores abren una lista con todas las opciones y la actual
marcada; las listas largas, como los idiomas, incluyen un buscador por nombre o
código. En la web autocompletan y muestran solo la mejor coincidencia: escribe y
pulsa Intro; las flechas recorren las demás opciones.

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
- Python 3.12 con `venv` para el motor local (también se admiten 3.11/3.13).
- Un servidor SeamlessM4T accesible para las rutas remotas y el respaldo.

En Fedora:

```sh
sudo dnf install pipewire pipewire-pulseaudio pulseaudio-utils \
  python3-gobject gtk4 libadwaita python3.12
```

## Instalación

Descargando el repositorio con `curl`, sin `git`:

```sh
curl -fL https://github.com/EroPerez/seamless-driver/archive/refs/heads/main.tar.gz | tar xz
cd seamless-driver-main
./install.sh
```

Instala antes los paquetes de «Requisitos (Linux)». La carpeta descargada se
puede borrar después; para desinstalar, vuelve a descargarla y ejecuta
`./uninstall.sh`. Para actualizar, repite los tres comandos.

Desde este directorio, sin necesidad de root:

```sh
./install.sh
```

El instalador copia la app, el icono y el lanzador para el usuario actual.
Crea un entorno Python privado e instala Whisper base INT8, Opus-MT es↔en
INT8 y las voces Piper `es_ES-sharvard-medium` y `en_US-lessac-medium`.
Los modelos ocupan aproximadamente **440 MiB**, más las dependencias.
Las descargas usan revisiones fijas y verificación SHA-256; los modelos
Opus se convierten localmente a CTranslate2. Las licencias y fichas de los
modelos se conservan junto a ellos.

Para reutilizar una copia compatible de los modelos:

```sh
./install.sh --models-source /ruta/a/modelos
```

La app conserva una copia propia; no depende del directorio de origen.
`SEAMLESS_DRIVER_LOCAL_PYTHON` permite elegir el intérprete para crear el
entorno. `--skip-local` omite su instalación explícitamente. Un fallo de
instalación del motor local devuelve un error; repite el comando para repararlo.
Las actualizaciones conservan tus ajustes: para activar el modo rápido en una
configuración anterior, selecciona **Rápido local** en Ajustes.

| Ruta | Contenido |
|---|---|
| `~/.local/share/seamless-driver/` | código de la app (`src/`) y recursos |
| `~/.local/share/seamless-driver/venv/` | dependencias privadas de inferencia |
| `~/.local/share/seamless-driver/models/` | modelos, licencias y manifiesto |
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
   `Listo`. En **Sistema** puedes comprobar los modelos locales; la API
   SeamlessM4T solo es necesaria para las rutas remotas y el respaldo.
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

- **Llamada**: estado del servicio y de la API, botón para iniciar o detener el
  puente, guía de dispositivos virtuales, medidores de nivel y estado de los
  lados A (tú) y B (persona remota), latencia de cada lado e historial de
  turnos.
- **Subtítulos**: vista grande de la última frase original y traducida, y
  activador de la ventana flotante. Cerrar la ventana flotante la oculta y
  desactiva el interruptor.
- **Sistema**: información del servicio local, estado de los dispositivos
  virtuales de PipeWire, comprobación de la API SeamlessM4T y lista de
  micrófonos y salidas físicas detectados.
- **Menú ☰**: conversación en este equipo, traducir texto y archivos y voz
  (`desktop/tools.py`).
- **Ajustes**: servidor principal, endpoint y formato por función, timeout, idiomas y voces,
  ruta de traducción, dispositivos físicos, parámetros VAD y subtítulos. Los
  cambios se guardan automáticamente; los de dispositivos y VAD se aplican al
  reiniciar el puente.

## Arquitectura

```
micrófono físico ──► VAD lado A ──► motor elegido ──► WAV traducido
                                                      │
                                                      ▼
                             sink virtual seamless_driver_mic_sink
                                                      │ (remap-source)
                                                      ▼
                                      Seamless Driver Mic (llamada)

app de llamadas ──► altavoz virtual Seamless Driver Call
                              │ (monitor)
                              ▼
                    VAD lado B ──► motor elegido ──► WAV traducido
                                                      │
                                                      ▼
                                      auriculares / altavoz físico
```

## Estructura del proyecto

```
src/seamless_driver/
  core/        client.py     cliente de los servidores, configuración y línea de comandos
  audio/       bridge.py     puente de la llamada: VAD, traducción y reproducción
               devices.py    dispositivos virtuales y físicos
               capture.py    captura y reproducción en cada sistema
  engines/     local.py      motor local (Whisper, Opus-MT, Piper) y su worker
               xtts.py       voz personalizada y su worker
  web/         daemon.py     servicio local en 127.0.0.1:8766
               server.py     rutas HTTP de las herramientas
               static/       interfaz web
  desktop/     app.py        app GTK4 + libadwaita
               tools.py      conversación, texto y archivos de voz
               combo.py      fila con lista desplegable y buscador
  installers/  modelos locales, XTTS y la instalación en Windows y macOS
  i18n.py      textos en inglés e iconos, para las dos interfaces
  paths.py     rutas del proyecto
assets/        iconos
packaging/     plantillas del lanzador y del servicio
requirements/  dependencias de Python
tests/         pruebas
tools/         servidores de voz con Gufo
```

Los detalles de cada turno se conservan en el historial (texto original,
traducción, latencia, ruta usada, avisos y errores). El puente se reinicia solo
si PipeWire recrea o pierde dispositivos, y las operaciones sobre dispositivos
virtuales están serializadas para evitar módulos duplicados.

## Configuración

La configuración se guarda en `~/.config/seamless-driver/config.json` (o en la
ruta indicada con `--config` o la variable `SEAMLESS_DRIVER_CONFIG`). La URL por
defecto se toma de `SEAMLESS_M4T_URL` si existe; si no, es
`http://127.0.0.1:8081`.

| Clave | Por defecto | Uso |
|---|---|---|
| `base_url` | `http://127.0.0.1:8081` | servidor principal, para las funciones sin endpoint propio |
| `api_key` | vacío | clave opcional del servidor principal; no se envía a otros servidores |
| `endpoints` | servidor principal | URL, formato, modelo, clave y voz de cada función (ver abajo) |
| `language_a` / `language_b` | `spa` / `eng` | idiomas de los lados A (tú) y B (persona remota) |
| `speaker_a` / `speaker_b` | `0` / `1` | voces (0–199) usadas al traducir hacia cada lado |
| `pipeline` | `local` | `local`, `s2st` o `cascade` |
| `streaming` | `true` | puente de escritorio por fragmentos con salida PCM persistente |
| `stream_chunk_ms` | `4000` | máximo por fragmento continuo (1500–10000 ms) |
| `stream_silence_ms` | `400` | pausa que cierra un fragmento (200–1000 ms) |
| `fallback` | `true` | local → SeamlessM4T S2ST → cascada cuando hay un fallo |
| `subtitles` | `true` | transcribir y traducir texto tras cada turno |
| `timeout_s` | `120` | timeout de las peticiones a SeamlessM4T |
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

### Endpoints por función

Lo que envía la app a cada servidor y lo que debe responder está en
[docs/SERVIDORES.md](docs/SERVIDORES.md).

En **Ajustes → Endpoints por función** (también en la app web) se elige el
servidor y el formato de cada función:

| Función | Clave | Formatos |
|---|---|---|
| Voz a voz | `s2st` | `seamless`, `gufo` |
| Voz a texto | `asr` | `seamless`, `gufo`, `openai` |
| Texto a texto | `translate` | `seamless`, `responses`, `chat` |
| Texto a voz | `tts` | `seamless`, `gufo`, `openai` |

La URL puede ser completa, solo el servidor (`http://127.0.0.1:8095`, se añade la
ruta habitual del formato), una ruta sobre el servidor principal
(`/v1/translate`) o vacía. Desde la terminal:

```sh
python3 src/seamless_driver/core/client.py config set \
  endpoints.asr.url=http://127.0.0.1:8096 endpoints.asr.format=gufo
```

### Usar Gufo

En **Ajustes → Endpoints por función**, **Detectar Gufo** busca en este equipo los
servidores en marcha y asigna a cada uno lo que sabe hacer. Lo que Gufo no sirva
se queda en el servidor principal, así que se pueden combinar. **Restablecer**
vuelve a usar el servidor principal para todo. Si cambias los servidores en
marcha, vuelve a pulsar el botón: la detección no se repite sola.

#### Variante A: el Gufo de strix-serve

Si ya usas [strix-serve](https://github.com/EroPerez/strix-serve), la detección
encuentra lo que tenga en marcha en los puertos 8080 a 8089:

| Función | Servidor de strix-serve |
|---|---|
| Texto a texto | el LLM principal, con el modelo `local` |
| Voz a texto | `strix-serve add asr seamless-m4t-v2` |
| Texto a voz | `strix-serve add tts seamless-m4t-v2` |
| Voz a voz | ninguno: Gufo no la ofrece; usa el servidor principal o la variante B |

- Con las tres primeras, elige la ruta **SeamlessM4T en cascada**: no necesita
  ningún otro servidor. El LLM solo interviene en esa ruta y en los subtítulos.
- `add asr` y `add tts` necesitan una versión de strix-serve que los incluya y la
  extensión `seamless_m4t_v2` instalada; los pasos están en su README.
- strix-serve ocupa el 8081 con su primer modelo adicional, y es el puerto habitual
  de SeamlessM4T. Si usas ambos, cambia uno; si no, la ruta S2ST directa fallará.
- `local` es el modelo principal de strix-serve: sigue funcionando al cambiarlo
  con `strix-serve use`.
- Para pasar por LiteLLM, pon a mano la URL `http://127.0.0.1:4000`, el modelo
  (`gufo/<id>`) y tu clave en «Texto a texto».

#### Variante B: también la voz con Gufo

`tools/gufo-servers.sh` compila la extensión `seamless_m4t_v2` de
[gufo-extensions](https://github.com/EroPerez/gufo-extensions) y arranca sus
servidores con podman, accesibles solo desde este equipo:

```sh
tools/gufo-servers.sh start        # o solo algunos: start s2st
```

| Función | Servidor | Puerto |
|---|---|---|
| Voz a voz | `seamless_server` (devuelve también el texto traducido) | 8095 |
| Voz a texto | `gufo serve asr` | 8096 |
| Texto a voz | `gufo serve tts` | 8097 |

Pulsa después **Detectar Gufo**. Para S2ST sin subtítulos basta con `s2st`. Cada
servidor carga su copia del modelo, y no arrancan solos al iniciar sesión. `stop`
y `status` los detienen y muestran. `GUFO_EXTENSION_DIR` y `GUFO_SEAMLESS_MODEL`
indican otras rutas para la extensión y el modelo.

Gufo no permite elegir el hablante 0–199 en texto a voz; en voz a voz sí funciona.

### Actualizar la app

Cerrar la ventana solo la oculta. Para salir del todo usa **Menú → Salir de la
interfaz** o `Ctrl+Q`. `install.sh` y `uninstall.sh` cierran la ventana que esté
abierta; después de instalar, vuelve a abrir la app.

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
| `GET /api/health` | comprueba los servidores de todas las funciones |
| `POST /api/health` | prueba URL, clave, timeout y endpoints sin guardarlos |
| `GET /api/endpoints/gufo` | detecta los servidores Gufo locales, sin guardar nada |
| `GET /api/version` | versión y estado básico del servicio |
| `GET /` | interfaz web (`src/seamless_driver/web/static/index.html`) |
| `POST /api/voice-reference` | recibe el WAV de referencia y devuelve su ruta |
| `POST /api/bridge/start` | inicia el puente manos libres |
| `POST /api/bridge/stop` | detiene el puente |
| `POST /api/bridge/restart` | reinicia el puente |
| `POST /api/turns/clear` | limpia el historial de turnos |

Los errores se devuelven como `{"error": "...", "code": "..."}`. El puerto se
puede cambiar con `--port` o con `SEAMLESS_DRIVER_DAEMON_PORT` (la app usa la
misma variable).

## Uso sin la app de escritorio

### Interfaz web

`src/seamless_driver/web/static/index.html` es la única página. Reproduce la app de escritorio (Llamada,
Subtítulos, Sistema y Ajustes) y la sirve el propio servicio:

```sh
python3 src/seamless_driver/web/daemon.py --open
```

Abre <http://127.0.0.1:8766/>. El menú ☰ añade las herramientas: conversar entre
dos lados con el micrófono, traducir texto (T2TT), transcribir audios (ASR),
traducir voz desde archivo (S2ST) y sintetizar voz (T2ST). La app GTK tiene las
mismas en su menú ☰; allí la conversación usa el micrófono y la salida elegidos
en Ajustes, y no se puede iniciar con el puente de llamadas en marcha.

`python3 src/seamless_driver/web/server.py` (puerto 8765) sigue sirviendo la misma página solo para esas
herramientas: no controla el puente de llamadas, así que aparece como «Servicio
sin conexión».

### Línea de comandos

```sh
python3 src/seamless_driver/core/client.py health
python3 src/seamless_driver/core/client.py models
python3 src/seamless_driver/core/client.py translate "Buenos días" --from spa --to eng
python3 src/seamless_driver/core/client.py asr turno.wav --lang spa
python3 src/seamless_driver/core/client.py tts "Hola a todos" --lang spa --speaker 1 -o hola.wav
python3 src/seamless_driver/core/client.py s2st turno.wav --from spa --to eng --speaker 1 -o traduccion.wav
python3 src/seamless_driver/core/client.py config show
python3 src/seamless_driver/core/client.py config set language_a=fra language_b=eng pipeline=cascade
```

Cualquier subcomando acepta `--url`, `--config` y `--timeout` antes del comando.
El servicio local también se puede ejecutar a mano:

```sh
python3 src/seamless_driver/web/daemon.py --port 8766 --config ~/.config/seamless-driver/config.json
python3 src/seamless_driver/web/daemon.py --teardown-audio   # descarga los dispositivos virtuales
```

## Ruta de traducción

- **Rápido local** (por defecto): Whisper base transcribe, Opus-MT traduce
  español ↔ inglés y Piper sintetiza la voz. Devuelve también ambos textos,
  sin peticiones remotas. Piper usa una voz fija por idioma; los números de
  voz solo se aplican a SeamlessM4T. La primera frase incluye la carga de modelos.
- **S2ST directo**: el audio capturado se envía a
  `POST /v1/audio/translations` del servidor SeamlessM4T.
- **Cascada**: `POST /v1/audio/transcriptions` → `POST /v1/translate` →
  `POST /v1/audio/speech`. Devuelve también el texto de origen y el traducido.
- **Respaldo automático**: si la ruta local falla o no cubre los idiomas,
  reintenta con SeamlessM4T S2ST y después con cascada si hace falta.
  Si está desactivado, se devuelve el error sin enviar el audio al servidor.
  El historial indica la ruta realmente utilizada y los avisos.

Los audios se capturan como PCM 16 bits, mono, 16 kHz y se envían como WAV. Las
respuestas de Piper son WAV mono a la frecuencia de su voz. Los subtítulos
locales vienen con la traducción; en S2ST se generan en segundo plano con
ASR + T2TT sin bloquear la reproducción.

## Streaming en el puente de escritorio

En **Ajustes → Puente de audio y detección de voz** está activada la traducción
por fragmentos. Se envía audio tras 400 ms de pausa o, si la voz continúa,
cada 4 segundos como máximo. Captura, inferencia y reproducción se solapan.
Los cambios requieren reiniciar el puente. Desactivar esta opción restaura
los límites de frase tradicionales.

- **Local:** precarga los modelos al iniciar; Piper entrega cada oración en
  cuanto está sintetizada mediante eventos de audio del proceso local.
- **SeamlessM4T S2ST y cascada:** procesan los mismos fragmentos. La API actual
  devuelve un WAV completo por petición: esto es streaming por fragmentos en
  el cliente, no inferencia de voz streaming nativa del servidor.
- **Salida:** `pacat` mantiene una conexión PCM por lado, sin escribir archivos
  temporales; reinicia la conexión si cambia la frecuencia de voz o se interrumpe.
- **Turnos:** cada lado tiene su propio hilo y cola de traducción. Qué pasa al
  hablar a la vez lo decide `overlap`.
- **Respaldo:** si Piper ya emitió audio, un error posterior no reenvía toda la
  intervención a SeamlessM4T, evitando repetir lo que ya se escuchó.
- **Saturación:** las colas admiten 32 fragmentos de inferencia por lado y 256
  de salida. Si el motor no sigue el ritmo se acumula retraso, y solo al llenarse
  se omiten fragmentos con aviso.

El historial indica el tiempo desde el cierre del fragmento hasta el primer
audio **encolado**; no mide el instante físicamente audible ni incluye la
captura o el silencio anterior. Whisper sigue reconociendo fragmentos completos,
sin hipótesis parciales revisables. El corte máximo puede dividir palabras o
perder contexto: aumenta su duración si prima la calidad, especialmente con
SeamlessM4T. La app web conserva su flujo por turnos.

## Voz personalizada (XTTS v2, opcional)

Con `./install.sh --with-xtts` se instala XTTS v2 en un entorno independiente
(`venv-xtts`). En **Ajustes → Puente de audio** activa «Usar mi voz al traducir
hacia la llamada» y elige un WAV PCM 16 bits mono de 3 a 60 segundos. Solo se
aplica a lo que escucha la persona remota; si XTTS falla antes de emitir audio,
el turno continúa con la voz normal.

La referencia se procesa localmente y no se envía a ningún servidor. La voz es
una aproximación a tu timbre, no una copia exacta de tu entonación. XTTS usa la
licencia de Coqui incluida en sus pesos; revísala antes de un uso comercial.

> En este equipo, sin GPU compatible con PyTorch, una frase corta tardó unos
> 11 s hasta el primer fragmento en CPU. Es funcional, pero demasiado lento para
> una llamada en tiempo real; con GPU o una frase más larga conviene medir antes
> de activarlo. El modo rápido de Piper no usa XTTS.

## Pruebas

```sh
python3 -m unittest discover -s tests -v
```

Las pruebas cubren el cliente SeamlessM4T, la app web, el VAD y conversión de
audio, la creación y limpieza de dispositivos virtuales (con `pactl`
simulado), el puente con procesos simulados, la API del servicio local y la
validación de la configuración. No necesitan el servidor real ni tocar el audio
del sistema.
