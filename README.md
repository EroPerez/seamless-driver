# Seamless Driver

Pequeño puente local para configurar y usar una API **SeamlessM4T** (por defecto en
`http://127.0.0.1:8081`) desde una app web de conversación y desde la línea de
comandos. Todo usa solo la biblioteca estándar de Python 3 y JavaScript del navegador:
no hay dependencias que instalar.

La app permite:

- Conversar entre dos idiomas con **S2ST** (`/v1/audio/translations`), con turnos
  alternos automáticos, manos libres con detección de voz o pulsar para hablar.
- Escuchar la voz traducida por el altavoz elegido y ver subtítulos asíncronos
  (ASR + T2TT) sin bloquear el audio.
- Probar **T2TT** por `/v1/translate` y `/v1/responses`.
- Transcribir audios (ASR), traducir voz desde un archivo (S2ST) y sintetizar voz
  (T2ST) desde texto.
- Guardar la URL, los idiomas, las voces y los ajustes de VAD en el equipo.
- Usar una cascada de respaldo `ASR → T2TT → TTS` si se elige o si falla S2ST.

## Inicio rápido

Con la API SeamlessM4T ya levantada en `http://127.0.0.1:8081`:

```sh
python3 app.py
```

Abre <http://127.0.0.1:8765> en el navegador. Opciones útiles:

```sh
python3 app.py --no-browser
python3 app.py --port 8766 --url http://127.0.0.1:8081
python3 app.py --config ~/mi-config-seamless.json
```

Para usar el micrófono, el navegador debe abrir la app en `localhost` o
`127.0.0.1` y conceder el permiso cuando lo pida. La salida de audio concreta se
puede elegir en Chrome/Edge mediante `HTMLMediaElement.setSinkId`; en otros
navegadores se usa la salida del sistema.

## Conversación en vivo

1. Comprueba la píldora de conexión de la cabecera; debe indicar `M4T 2.2.0`
   (o la versión del servidor) en verde.
2. Elige los idiomas de los lados **A** y **B** (códigos ISO como `spa`, `eng`,
   `fra`, `deu`, `por`, `cat`, `jpn`…) y pulsa **Iniciar conversación**.
3. En **Manos libres**, cada lado habla cuando su panel está activo. El VAD abre
   la captura al superar el umbral y la cierra tras el silencio configurado.
4. En **Pulsar para hablar**, mantén pulsado el panel del lado que habla y suelta
   para enviar el turno.
5. El audio traducido se reproduce en el lado contrario. Con **Alternar turno**
   activado, el turno pasa automáticamente al otro participante.
6. Si los subtítulos están activados, tras recibir el audio se transcribe el
   turno y se traduce el texto en paralelo. El historial guarda cada turno y
   permite volver a reproducirlo.

Los altavoces y micrófonos se eligen en **Ajustes → Captura y audio**. Si el
micrófono guardado ya no existe, la app avisa y usa el predeterminado. En modo
pulsar para hablar, pulsar mientras suena una respuesta corta la reproducción
(barge-in).

## Ruta de traducción

- **S2ST directo** (por defecto): el audio capturado se envía a
  `POST /v1/audio/translations` y el WAV traducido vuelve de inmediato. Es la
  ruta recomendada para mantener baja la latencia.
- **Cascada**: `POST /v1/audio/transcriptions` → `POST /v1/translate` →
  `POST /v1/audio/speech`. Devuelve también el texto de origen y el traducido.
- **Respaldo automático**: si S2ST falla y la casilla está activa, el turno se
  reintenta por la cascada y se muestra un aviso en el historial.

Los audios se convierten en el navegador a WAV PCM 16 bits, mono, 16 kHz antes de
enviarse. Las respuestas de voz del servidor también son WAV 16 kHz mono.

## Pestañas

- **En vivo**: conversación, ruta de audio, estadísticas, historial y subtítulos.
- **Texto**: traducción T2TT con `/v1/translate` o `/v1/responses`, copia y
  escucha del resultado.
- **Archivos**: transcripción ASR, traducción S2ST de un audio y T2ST desde texto.
- **Ajustes**: URL, API key opcional, timeout, idiomas, voces, pipeline,
  subtítulos, VAD y dispositivos.

## Configuración

La configuración se guarda en `~/.config/seamless-driver/config.json` (o en la
ruta indicada con `--config` o la variable `SEAMLESS_DRIVER_CONFIG`). La URL por
defecto se toma de `SEAMLESS_M4T_URL` si existe; si no, es
`http://127.0.0.1:8081`.

| Clave | Por defecto | Uso |
|---|---|---|
| `base_url` | `http://127.0.0.1:8081` | URL base de la API SeamlessM4T |
| `api_key` | vacío | clave opcional si hay un proxy delante |
| `language_a` / `language_b` | `spa` / `eng` | idiomas de los lados A y B |
| `speaker_a` / `speaker_b` | `0` / `1` | voces (0–199) del audio devuelto al lado contrario |
| `pipeline` | `s2st` | `s2st` o `cascade` |
| `fallback` | `true` | reintentar por cascada si falla S2ST |
| `subtitles` | `true` | transcribir y traducir tras devolver el audio |
| `timeout_s` | `120` | timeout de las peticiones a SeamlessM4T |
| `vad_threshold` | `0.018` | RMS mínimo para detectar voz |
| `silence_ms` | `700` | silencio para cerrar una intervención |
| `min_utterance_ms` | `350` | duración mínima de voz válida |
| `max_utterance_ms` | `12000` | duración máxima por turno |
| `auto_turn` | `true` | alternar el turno tras cada respuesta |
| `input_device` / `output_device` | vacío | `deviceId` del navegador |

## Línea de comandos

El driver también funciona sin levantar la app:

```sh
python3 seamless_driver.py health
python3 seamless_driver.py models
python3 seamless_driver.py translate "Buenos días" --from spa --to eng
python3 seamless_driver.py translate "Buenos días" --from spa --to eng --responses
python3 seamless_driver.py asr turno.wav --lang spa
python3 seamless_driver.py tts "Hola a todos" --lang spa --speaker 1 -o hola.wav
python3 seamless_driver.py s2st turno.wav --from spa --to eng --speaker 1 -o traduccion.wav
python3 seamless_driver.py config show
python3 seamless_driver.py config set language_a=fra language_b=eng speaker_b=2 pipeline=cascade
```

Cualquier subcomando acepta `--url`, `--config` y `--timeout` antes del comando.

## API local de la app

La app escucha en `127.0.0.1:8765` y reenvía al servidor configurado:

| Método y ruta | Descripción |
|---|---|
| `GET /` y `GET /static/*` | interfaz web |
| `GET /api/config` | configuración actual |
| `PUT /api/config` | actualiza y valida claves de la configuración |
| `GET /api/languages` | códigos y nombres de idiomas admitidos |
| `GET /api/health` | comprueba `/health` de SeamlessM4T |
| `POST /api/health` | prueba una URL/timeout/api_key sin guardarlos |
| `POST /api/translate` | T2TT por `translate` o `responses` |
| `POST /api/tts` | texto a voz (devuelve WAV) |
| `POST /api/asr?language=spa` | transcripción de audio (cuerpo binario) |
| `POST /api/s2st?source_lang=spa&target_lang=eng&speaker_id=1` | voz a voz (devuelve WAV) |
| `POST /api/conversation/turn?direction=a2b` | turno de conversación (JSON con `audio_base64`) |
| `POST /api/conversation/transcript?source_lang=spa&target_lang=eng` | subtítulos ASR + T2TT |

Los errores se devuelven como `{"error": "...", "code": "..."}`. La app no tiene
autenticación: por defecto solo escucha en `127.0.0.1`. Si se expone con `--host`
en otra interfaz, hazlo solo en una red de confianza.

## Pruebas

```sh
python3 -m unittest discover -s tests -v
```

Las pruebas levantan un servidor SeamlessM4T falso local y cubren multipart,
traducción, ASR/TTS/S2ST, fallback, subtítulos asíncronos, configuración y
rutas de la app. No necesitan el servicio real ni conexión a red externa.
