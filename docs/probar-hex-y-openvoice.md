# Cómo probar Hex y OpenVoice

Las dos funciones son opcionales y se prueban por separado, en Linux y con la app ya
instalada. Ejecuta las órdenes desde la carpeta del repositorio:

```sh
git switch main && git pull
```

Los nombres `frase.wav` y `mi-voz.wav` son ejemplos: usa tus propias grabaciones.

## 1. Hex: reconocer la voz con sus modelos

### Preparar

1. Instala [Hex](https://github.com/anomalyco/hex), ábrelo y descarga en él al menos un
   modelo que admita tu idioma. Comprueba que dicta bien por sí solo.
2. Actualiza Seamless Driver, sin volver a descargar modelos, y abre la app:

   ```sh
   ./install.sh --skip-models
   ```

3. En **Ajustes → Motores → Reconocimiento de voz** elige **Hex**.

### Comprobar

| Prueba | Qué debe pasar |
|---|---|
| Mira **Modelo de Hex** con Hex abierto | Salen los modelos que ya tienes descargados, y solo esos |
| Traduce una frase con Hex abierto (orden de abajo) | `engines` empieza por `Hex` y `warnings` está vacío |
| Cierra Hex del todo (`hex quit`) y repite | Igual; la primera frase tarda más porque se carga el modelo |
| Haz una llamada corta con el puente iniciado | El historial no muestra avisos de Hex, y la orden de los turnos (abajo) dice `Hex` |
| Elige otro modelo en **Modelo de Hex** y repite | El texto puede cambiar; `engines` sigue empezando por `Hex` |
| Activa **Modo simultáneo** y reinicia el puente | La orden de los turnos dice `Parakeet v3`: ahí no se usa Hex |

Con el servicio en marcha, esta orden traduce una grabación y dice qué motores se usaron:

```sh
curl -s --data-binary @frase.wav -H 'Content-Type: audio/wav' \
  'http://127.0.0.1:8766/api/s2st?source_lang=spa&target_lang=eng' \
  | python3 -c 'import json,sys; r=json.load(sys.stdin); r.pop("audio_base64",None); print(json.dumps(r,indent=2,ensure_ascii=False))'
```

El historial de la app no nombra los motores. Para verlos en los turnos de una llamada:

```sh
curl -s http://127.0.0.1:8766/api/state | python3 -c 'import json,sys; [print(t["side"], t["pipeline"], t["warnings"]) for t in json.load(sys.stdin)["bridge"]["turns"]]'
```

En la traducción de una grabación, `latency_ms` es el tiempo total. Repite la misma frase con **Parakeet v3** para comparar,
y descarta la primera medida de cada motor, que incluye la carga del modelo.

### Si algo falla

- **«Hex … No está instalado.»** La app busca `hex` en `~/.local/bin` y en el `PATH` del
  servicio, y necesita que Hex se haya abierto al menos una vez. Mira `command -v hex` y
  que exista `~/.local/share/hex/`.
- **«No se pudo usar Hex: …»** en el historial: ese turno se reconoció con otro motor
  instalado. El aviso dice el motivo, y Hex no se vuelve a intentar durante 30 segundos.
- **«no tiene ningún modelo descargado para este idioma»**: descarga uno en Hex.

Para volver a lo de antes, elige **Parakeet v3** en Ajustes.

## 2. OpenVoice: leer un texto con tu voz

No cambia las llamadas: se usa en **Archivos y voz**, desde la terminal o con la API.

### Preparar

1. Instálalo. Ocupa unos 5 GB más con español e inglés:

   ```sh
   ./install.sh --with-openvoice
   ```

2. Graba un WAV o MP3 con más de 5 segundos de voz, sin contar los silencios y sin ruido.
   Usa solo tu voz o la de alguien que te haya dado permiso.

### Comprobar

En la app: elige la grabación en **Ajustes → Grabación de referencia** (ahí, un WAV de 3 a
20 segundos), pulsa **Abrir** en **Clonar textos con OpenVoice**, activa **Leer con mi voz
(OpenVoice)**, escribe un texto y pulsa **Generar voz**.

O desde la terminal:

```sh
# Tu voz en español y en inglés
python3 src/seamless_driver/cli.py clone "Hola, esta es una prueba de mi voz." \
  --reference mi-voz.wav --lang spa -o clon-es.wav
python3 src/seamless_driver/cli.py clone "Hello, this is a test of my voice." \
  --reference mi-voz.wav --lang eng -o clon-en.wav

# Por el servicio, con la grabación elegida en Ajustes → Grabación de referencia
curl -X POST http://127.0.0.1:8766/api/voice-clone -H 'Content-Type: application/json' \
  -d '{"text": "Hola a todos", "target_lang": "spa", "speed": 1.0}' -o clon-api.wav
```

| Prueba | Qué debe pasar |
|---|---|
| Escucha `clon-es.wav` y `clon-en.wav` | El timbre se parece al tuyo; el acento es el de la voz base |
| Repite la petición `curl` | La segunda es más rápida: los modelos ya están cargados |
| Cambia `speed` a `0.8` y a `1.3` | Habla más despacio y más deprisa |
| Pide `--lang deu` | Error claro: ese idioma no está admitido |
| Usa una grabación de 2 segundos | Error claro: necesita más de 5 segundos de voz |

Si `clon-api.wav` no suena, ábrelo como texto: contendrá el mensaje de error.

## 3. Qué anotar

Aún no se ha probado Hex real, ni OpenVoice en Windows, macOS o Python 3.11 y 3.13. Lo más útil es:

- Sistema, versión de Hex y modelo usado.
- `latency_ms` con Hex y con Parakeet v3 para la misma frase.
- El texto exacto de cualquier aviso, del historial o de la terminal.
- Si el timbre de OpenVoice te convence frente a **Probar mi voz**, que usa NeuTTS Mini.

El registro del servicio se ve con
`journalctl --user -u seamless-driver-daemon.service -n 50`.
