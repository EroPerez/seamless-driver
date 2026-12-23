# Seamless Driver

Aplicación de escritorio para **Linux** que convierte tu equipo en un puente de
voz manos libres para llamadas remotas. Crea dispositivos virtuales de audio en
PipeWire/PulseAudio y traduce en ambos sentidos la conversación entre tú y la
persona remota con **Whisper base + Opus-MT + Piper**, instalados en el equipo.
**SeamlessM4T** sigue disponible como ruta seleccionable y respaldo.

- **Interfaz nativa** GTK4 + libadwaita, en español.
- **Micrófono virtual** `Seamless Driver Mic`: la app de llamadas recibe aquí tu
  voz traducida.
- **Altavoz virtual** `Seamless Driver Call`: la app de llamadas envía aquí la
  voz remota; el puente la captura y la traduce a tu oído.
- **Manos libres en ambos lados** con detección de voz (VAD) e interrupción
  (*barge-in*) cuando empiezas a hablar mientras suena la voz remota.
- **Subtítulos en vivo** en una ventana flotante compacta.
- Funciona con Zoom, Google Meet, Discord, navegadores y cualquier app que
  permita elegir micrófono y altavoz del sistema.

El modo rápido funciona sin conexión para **español ↔ inglés**. Con respaldo
activo, un error local o un idioma no cubierto envía el turno al servidor
SeamlessM4T indicado en **Ajustes** (por defecto `http://127.0.0.1:8081`).
La app también comprueba su estado. Durante la instalación se descargan
dependencias desde PyPI y modelos desde Hugging Face y Tatoeba.

## Requisitos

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
| `~/.local/share/seamless-driver/` | código de la app, `daemon.py` y recursos |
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
- Si empiezas a hablar mientras se reproduce la traducción de la persona
  remota, la reproducción se interrumpe.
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

Componentes:

- `desktop.py`: app de escritorio GTK4 + libadwaita. Habla con el servicio
  local por HTTP y muestra el estado, los medidores y los subtítulos.
- `daemon.py`: servicio local sin interfaz que escucha **solo** en
  `127.0.0.1:8766`. Es dueño del motor de audio, de los dispositivos virtuales
  y de la API JSON local; al apagarse detiene el puente y descarga los módulos.
- `audio_bridge.py`: motor de captura (`parec`), VAD por frames de 20 ms,
  traducción en un hilo trabajador, reproducción (`paplay`) con cola por lado e
  interrupción, y subtítulos asíncronos.
- `virtual_audio.py`: crea y comprueba los módulos de PipeWire con `pactl`
  (`module-null-sink` y `module-remap-source`) y enumera los dispositivos
  físicos. Los nombres visibles usan espacios duros para que PipeWire conserve
  `Seamless Driver Call` y `Seamless Driver Mic` al pasar los argumentos.
- `seamless_driver.py`: cliente HTTP de SeamlessM4T, configuración, S2ST,
  cascada ASR → T2TT → TTS, subtítulos y CLI.
- `local_pipeline.py` y `local_worker.py`: proceso persistente con Whisper,
  Opus-MT y Piper; conserva los modelos en memoria entre turnos.
- `install_local_models.py`: copia o descarga y verifica el perfil local.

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
| `silence_ms` | `700` | silencio para cerrar una frase (200–5000 ms) |
| `min_utterance_ms` | `350` | duración mínima de voz válida |
| `max_utterance_ms` | `12000` | duración máxima por turno antes de cortar |
| `auto_turn` | `true` | alternar el turno tras cada respuesta (app web) |
| `input_device` / `output_device` | vacío | `deviceId` del navegador (app web) |

### Endpoints por función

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
python3 seamless_driver.py config set \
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
| `POST /api/bridge/start` | inicia el puente manos libres |
| `POST /api/bridge/stop` | detiene el puente |
| `POST /api/bridge/restart` | reinicia el puente |
| `POST /api/turns/clear` | limpia el historial de turnos |

Los errores se devuelven como `{"error": "...", "code": "..."}`. El puerto se
puede cambiar con `--port` o con `SEAMLESS_DRIVER_DAEMON_PORT` (la app usa la
misma variable).

## Uso sin la app de escritorio

### App web

El proyecto conserva la app web original, útil para pruebas o para conversar
entre dos lados en el mismo equipo:

```sh
python3 app.py
```

Abre <http://127.0.0.1:8765> en el navegador. Opciones útiles:

```sh
python3 app.py --no-browser
python3 app.py --port 8765 --url http://127.0.0.1:8081
python3 app.py --config ~/mi-config-seamless.json
```

La app web permite conversar en local, con S2ST o cascada, alternar turnos, ver
subtítulos asíncronos, traducir texto (T2TT por `/v1/translate` o
`/v1/responses`), transcribir audios (ASR), traducir voz desde archivo (S2ST) y
sintetizar voz (T2ST).

### Línea de comandos

```sh
python3 seamless_driver.py health
python3 seamless_driver.py models
python3 seamless_driver.py translate "Buenos días" --from spa --to eng
python3 seamless_driver.py asr turno.wav --lang spa
python3 seamless_driver.py tts "Hola a todos" --lang spa --speaker 1 -o hola.wav
python3 seamless_driver.py s2st turno.wav --from spa --to eng --speaker 1 -o traduccion.wav
python3 seamless_driver.py config show
python3 seamless_driver.py config set language_a=fra language_b=eng pipeline=cascade
```

Cualquier subcomando acepta `--url`, `--config` y `--timeout` antes del comando.
El servicio local también se puede ejecutar a mano:

```sh
python3 daemon.py --port 8766 --config ~/.config/seamless-driver/config.json
python3 daemon.py --teardown-audio   # descarga los dispositivos virtuales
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
- **Interrupciones:** al empezar a hablar se corta la traducción remota que
  estaba sonando y se descartan sus resultados pendientes anteriores. Una petición
  HTTP ya enviada puede terminar en el servidor, pero su respuesta no se reproduce.
- **Respaldo:** si Piper ya emitió audio, un error posterior no reenvía toda la
  intervención a SeamlessM4T, evitando repetir lo que ya se escuchó.
- **Saturación:** las colas están limitadas (4 fragmentos de inferencia y 8 de
  salida). Si el motor no sigue el ritmo, se omiten fragmentos con aviso en lugar
  de acumular retraso indefinido.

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
