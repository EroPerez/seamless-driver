"""Textos de la interfaz en español e inglés e iconos, comunes a GTK y a la web.

El español es el texto de origen: las claves son las frases en español y los
huecos variables se numeran {0}, {1}…
"""

from __future__ import annotations

import locale
import os
import unicodedata

UI_LANGUAGES = ("auto", "es", "en")

EN: dict[str, str] = {
    # cabecera y menú
    "Secciones": "Sections", "Llamada": "Call", "Subtítulos": "Subtitles", "Sistema": "System",
    "Ajustes": "Settings", "Menú principal": "Main menu", "Iniciando…": "Starting…",
    "Iniciando el servicio local…": "Starting the local service…",
    "Conversación en este equipo": "Conversation on this computer",
    "Traducir texto": "Translate text", "Archivos y voz": "Files and voice",
    "Acerca de Seamless Driver": "About Seamless Driver", "Salir de la interfaz": "Quit interface",
    "Proyecto Seamless Driver": "Seamless Driver project",
    "Licencia MIT/X11. Tipografía Adwaita Sans (OFL) e iconos Adwaita de GNOME (LGPL-3.0 / CC BY-SA 3.0).":
        "MIT/X11 license. Adwaita Sans typeface (OFL) and GNOME Adwaita icons (LGPL-3.0 / CC BY-SA 3.0).",
    "Cerrar": "Close", "Buscar…": "Search…", "Sin resultados": "No results",
    # llamada
    "Tú": "You", "Persona remota": "Remote person",
    "Tu micrófono físico → micrófono virtual de la llamada": "Your physical microphone → the call's virtual microphone",
    "Altavoz virtual de la llamada → tus auriculares o altavoces": "The call's virtual speaker → your headphones or speakers",
    "En espera": "Idle", "Escuchando": "Listening", "Detectando voz": "Detecting speech",
    "Traduciendo": "Translating", "Reproduciendo": "Playing",
    "Procesando voz…": "Processing speech…",
    "Cancelado por interrupción": "Cancelled by interruption",
    "Sin respuestas todavía": "No responses yet",
    "Última respuesta: {0} s": "Last response: {0} s", "Última respuesta: {0} ms": "Last response: {0} ms",
    "Puente detenido": "Bridge stopped", "Puente iniciado": "Bridge started", "Llamada en curso": "Call in progress",
    "Inicia el puente para traducir tu voz y la de la persona remota.": "Start the bridge to translate your voice and the remote person's.",
    "El puente está traduciendo en ambos sentidos. Usa los dispositivos virtuales en tu app de llamadas; puedes minimizar esta ventana.":
        "The bridge is translating both ways. Use the virtual devices in your calling app; you can minimize this window.",
    "Iniciar puente": "Start bridge", "Detener puente": "Stop bridge", "Deteniendo…": "Stopping…",
    "Cómo usarlo en tu llamada": "How to use it in your call",
    "1. Inicia el puente y elige en Zoom, Meet, Discord o el navegador los dispositivos virtuales:":
        "1. Start the bridge and pick the virtual devices in Zoom, Meet, Discord or your browser:",
    "Micrófono de la llamada": "Call microphone", "Altavoz de la llamada": "Call speaker",
    "La app de llamadas captura aquí tu voz traducida.": "The calling app captures your translated voice here.",
    "La app de llamadas envía aquí la voz remota; el puente la escucha y traduce.":
        "The calling app sends the remote voice here; the bridge listens and translates it.",
    "2. Habla con naturalidad: la detección de voz (VAD) cierra cada frase y reproduce la traducción en el otro lado. Si empiezas a hablar mientras suena la voz remota, su traducción espera a que termines.":
        "2. Speak naturally: voice detection (VAD) closes each sentence and plays the translation on the other side. If you start talking while the remote voice plays, its translation waits until you finish.",
    "2. Habla con naturalidad: la detección de voz (VAD) cierra cada frase y reproduce la traducción en el otro lado. Si hablas mientras suena la voz remota, su traducción espera a que termines.":
        "2. Speak naturally: voice detection (VAD) closes each sentence and plays the translation on the other side. If you talk while the remote voice plays, its translation waits until you finish.",
    "Dispositivos físicos: micrófono {0} · salida {1}.": "Physical devices: microphone {0} · output {1}.",
    "predeterminado del sistema": "system default", "Predeterminado del sistema": "System default",
    "{0} (no disponible)": "{0} (unavailable)",
    "Historial de la llamada": "Call history", "Limpiar historial": "Clear history",
    "Historial borrado": "History cleared", "No se pudo limpiar el historial: {0}": "Could not clear the history: {0}",
    "Aún no hay turnos. Inicia el puente y habla con naturalidad; cada intervención aparecerá aquí.":
        "No turns yet. Start the bridge and speak naturally; each turn will show up here.",
    "Turno completado.": "Turn completed.",
    "Voz traducida reproducida en el otro lado.": "Translated voice played on the other side.",
    "Primer audio encolado: {0} s desde el cierre del fragmento.": "First audio queued: {0} s after the segment closed.",
    "Avisos: {0}": "Warnings: {0}", "Avisos: ": "Warnings: ", "Error: {0}": "Error: {0}",
    "No se pudo iniciar el puente: {0}": "Could not start the bridge: {0}",
    "No se pudo detener el puente: {0}": "Could not stop the bridge: {0}",
    # subtítulos
    "Subtítulos en vivo": "Live subtitles", "Aún no hay voz traducida.": "No translated speech yet.",
    "Cuando alguno de los dos hable, verás aquí la traducción.": "When either of you speaks, the translation appears here.",
    "Subtítulos desactivados en Ajustes.": "Subtitles are turned off in Settings.",
    "Activa «Generar subtítulos» para ver el texto de la conversación.": "Turn on “Generate subtitles” to see the conversation text.",
    "Esperando voz…": "Waiting for speech…",
    "Ventana flotante de subtítulos": "Floating subtitle window",
    "Muestra una ventana compacta con la traducción en tiempo real mientras el puente esté activo.":
        "Shows a compact window with the live translation while the bridge is active.",
    "Ventana flotante": "Floating window",
    "El navegador abre la ventana al pulsar «Iniciar puente». En Chrome y Edge queda siempre encima de las demás; en otros navegadores es una ventana normal y puede que debas permitir las ventanas emergentes.":
        "The browser opens the window when you press “Start bridge”. In Chrome and Edge it stays on top; in other browsers it is a normal window and you may need to allow pop-ups.",
    "Consejo para GNOME Wayland": "Tip for GNOME Wayland",
    "En GNOME Wayland el compositor decide qué ventana queda por encima de las demás. La ventana flotante permanece abierta y se actualiza durante la llamada; si tu escritorio ofrece «Siempre encima» en el menú de la ventana, actívalo para mantenerla visible sobre la app de llamadas.":
        "On GNOME Wayland the compositor decides which window stays on top. The floating window stays open and updates during the call; if your desktop offers “Always on Top” in the window menu, enable it to keep it above the calling app.",
    "Subtítulos — Seamless Driver": "Subtitles — Seamless Driver",
    "El navegador bloqueó la ventana de subtítulos.": "The browser blocked the subtitle window.",
    "Cierra esta pestaña para salir de la interfaz.": "Close this tab to quit the interface.",
    # sistema
    "Servicio local": "Local service", "Sin conexión": "Offline",
    "Actualizar dispositivos": "Refresh devices",
    "Dispositivos actualizados": "Devices refreshed",
    "No se pudieron actualizar los dispositivos: {0}": "Could not refresh the devices: {0}",
    "Dispositivos virtuales de PipeWire": "PipeWire virtual devices", "Dispositivos virtuales": "Virtual devices",
    "El puente los crea automáticamente al iniciar. Si reinicias PipeWire o desaparecen, se vuelven a crear solos.":
        "The bridge creates them when it starts. If you restart PipeWire or they disappear, they are recreated.",
    "Son cables de audio instalados en el sistema; la app no puede crearlos.":
        "These are audio cables installed on the system; the app cannot create them.",
    "Seamless Driver Call: comprobando…": "Seamless Driver Call: checking…",
    "Seamless Driver Mic: comprobando…": "Seamless Driver Mic: checking…",
    "Seamless Driver Call: sin conexión": "Seamless Driver Call: offline",
    "Seamless Driver Mic: sin conexión": "Seamless Driver Mic: offline",
    "Seamless Driver Call: {0}": "Seamless Driver Call: {0}", "Seamless Driver Mic: {0}": "Seamless Driver Mic: {0}",
    "disponible": "available", "no disponible": "unavailable",
    "Nombres internos: seamless_driver_call (salida) y seamless_driver_mic_sink / seamless_driver_mic (micrófono).":
        "Internal names: seamless_driver_call (output) and seamless_driver_mic_sink / seamless_driver_mic (microphone).",
    "Comprobando…": "Checking…",
    "Dispositivos físicos detectados": "Detected physical devices", "Micrófonos": "Microphones", "Salidas": "Outputs",
    "Servicio local activo · versión {0} · PID {1} · puerto {2} · en marcha desde hace {3}.":
        "Local service running · version {0} · PID {1} · port {2} · up for {3}.",
    "Estado no disponible": "Status unavailable",
    "No se detectaron micrófonos físicos.": "No physical microphones detected.",
    "No se detectaron salidas de audio.": "No audio outputs detected.",
    "Servicio sin conexión": "Service offline", "Servicio no disponible": "Service unavailable",
    "Sin conexión con el servicio": "No connection to the service",
    "Sin conexión con el servicio local": "No connection to the local service",
    "Iniciando o reconectando con el servicio local de Seamless Driver…": "Starting or reconnecting to the Seamless Driver local service…",
    "No se puede conectar con el servicio local. Se reintentará automáticamente.": "Cannot connect to the local service. It will retry automatically.",
    "No se puede conectar con el servicio local: {0}": "Cannot connect to the local service: {0}",
    "el servicio local respondió {0}": "the local service answered {0}",
    "respuesta inválida del servicio local": "invalid response from the local service",
    "respuesta inesperada del servicio local": "unexpected response from the local service",
    "Sin conexión: {0}": "Offline: {0}",
    "Puente activo": "Bridge active", "Dispositivos pendientes": "Devices pending", "Listo": "Ready",
    # ajustes
    "Menos": "Less", "Más": "More",
    "Idiomas y voces": "Languages and voices",
    "Idioma del lado A (tú)": "Side A language (you)", "Idioma del lado B (persona remota)": "Side B language (remote person)",
    "Voz del lado A": "Side A voice", "Voz del lado B": "Side B voice",
    "Puente de audio y detección de voz": "Audio bridge and voice detection",
    "Los cambios de dispositivos y VAD se aplican al reiniciar el puente.": "Device and VAD changes apply when the bridge restarts.",
    "Mejorar lo que digo": "Improve what I say",
    "Con el mismo idioma en los dos lados, corrige errores y muletillas y reformula la frase antes de decirla. Solo en español e inglés.":
        "With the same language on both sides, fixes mistakes and filler words and rephrases the sentence before saying it. Spanish and English only.",
    "Traducción por fragmentos": "Chunked translation",
    "Modo simultáneo": "Simultaneous mode", "En curso…": "In progress…",
    "Traduce mientras se habla, sin esperar al final de la frase. Usa bastante más procesador y necesita Parakeet.":
        "Translates while someone is speaking, without waiting for the end of the sentence. Uses considerably more CPU and needs Parakeet.",
    "Duración máxima del fragmento": "Maximum chunk length",
    "Milisegundos. Fragmentos cortos responden antes, pero pierden contexto.": "Milliseconds. Short chunks answer sooner but lose context.",
    "Pausa entre fragmentos": "Pause between chunks",
    "Milisegundos de silencio para enviar antes del máximo.": "Milliseconds of silence to send before the maximum.",
    "Usar mi voz al traducir hacia la llamada": "Use my voice for translations into the call",
    "Grabación de referencia": "Reference recording",
    "Apagar micrófono": "Turn microphone off", "Encender micrófono": "Turn microphone on",
    "Micrófono apagado": "Microphone off",
    "No se pudo cambiar el micrófono: {0}": "Could not change the microphone: {0}",
    "Probar mi voz": "Test my voice",
    "Oye el texto de tu grabación traducido, tal como lo oirá la otra persona.": "Hear the text of your recording translated, just as the other person will hear it.",
    "Preparando tu voz…": "Preparing your voice…",
    "No se usa tu voz: {0}": "Your voice is not used: {0}",
    "NeuTTS Mini no admite este idioma: {0}": "NeuTTS Mini does not support this language: {0}",
    "Selecciona un archivo WAV con tu voz en Ajustes.": "Choose a WAV file with your voice in Settings.",
    "El archivo no es un WAV PCM válido.": "The file is not a valid PCM WAV.",
    "La grabación debe durar entre 3 y 20 segundos (mejor, de 5 a 8).": "The recording must last between 3 and 20 seconds (5 to 8 is best).",
    "No se usó tu voz: {0}": "Your voice was not used: {0}",
    "No se pudo usar tu voz: {0}": "Your voice could not be used: {0}",
    "No se mejora lo que dices: {0}": "What you say is not being improved: {0}",
    "solo se puede en español e inglés.": "only Spanish and English are supported.",
    "falta su modelo; repite la instalación para descargarlo.": "its model is missing; run the installation again to download it.",
    "El modo simultáneo necesita Parakeet y un idioma que admita; este lado se traduce por fragmentos.":
        "Simultaneous mode needs Parakeet and a language it supports; this side is translated in chunks.",
    "El equipo no da abasto en modo simultáneo. Prueba la traducción por fragmentos.":
        "This computer cannot keep up in simultaneous mode. Try chunked translation.",
    "La persona remota oye tu voz imitada.": "The remote person hears an imitation of your voice.",
    "La persona remota oye una voz estándar. Para que oiga la tuya, actívala en Ajustes → Idiomas y voces.": "The remote person hears a standard voice. To let them hear yours, turn it on in Settings → Languages and voices.",
    "falta la grabación de referencia.": "the reference recording is missing.",
    "falta el texto exacto de la grabación.": "the exact text of the recording is missing.",
    "NeuTTS Mini no está instalado; acepta sus condiciones en Hugging Face y repite la instalación.": "NeuTTS Mini is not installed; accept its terms on Hugging Face and run the installation again.",
    "Sin archivo": "No file", "Elegir WAV…": "Choose WAV…", "Elegir grabación de tu voz": "Choose a recording of your voice",
    "Audio WAV": "WAV audio",
    "Si habláis a la vez": "If you talk at once", "Qué hacer con la traducción del interlocutor.": "What to do with the other person's translation.",
    "Esperar a que termines": "Wait until you finish", "Sonar a la vez": "Play at the same time",
    "Interrumpirla (se pierde)": "Interrupt it (it is lost)",
    "Micrófono físico": "Physical microphone", "Auriculares o altavoz de salida": "Output headphones or speaker",
    "Umbral VAD del micrófono": "Microphone VAD threshold", "RMS mínimo para detectar tu voz (0,001–0,5).": "Minimum RMS to detect your voice (0.001–0.5).",
    "Umbral VAD de la llamada": "Call VAD threshold", "RMS mínimo para detectar la voz remota (0,001–0,5).": "Minimum RMS to detect the remote voice (0.001–0.5).",
    "Silencio para cerrar frase": "Silence that ends a sentence", "Milisegundos de silencio antes de enviar el turno.": "Milliseconds of silence before sending the turn.",
    "Duración mínima de voz": "Minimum speech length", "Milisegundos mínimos para considerar una frase.": "Minimum milliseconds to count as a sentence.",
    "Duración máxima por turno": "Maximum turn length", "Corta frases muy largas y las envía a traducir.": "Cuts very long sentences and sends them for translation.",
    "Generar subtítulos": "Generate subtitles",
    "Turnos automáticos": "Automatic turns", "Alternar el turno activo tras cada respuesta.": "Switch the active turn after each response.",
    "Guardado": "Saved", "Los ajustes se guardan automáticamente en ~/.config/seamless-driver/config.json.":
        "Settings are saved automatically in ~/.config/seamless-driver/config.json.",
    "Estado": "Status", "Guardando…": "Saving…",
    "Error al guardar": "Save failed", "No se pudieron guardar los ajustes: {0}": "Could not save the settings: {0}",
    "Interfaz": "Interface", "Idioma de los menús y textos.": "Language of menus and labels.",
    "Idioma de la interfaz": "Interface language", "Automático (sistema)": "Automatic (system)",
    # herramientas de la web
    "Idiomas de la conversación": "Conversation languages", "Lado A": "Side A", "Lado B": "Side B",
    "Idioma del lado A": "Side A language", "Idioma del lado B": "Side B language",
    "Intercambiar idiomas y voces": "Swap languages and voices", "Intercambiar idiomas": "Swap languages",
    "Modo de captura": "Capture mode", "Manos libres": "Hands-free", "Pulsar para hablar": "Push to talk",
    "Tras cada turno pasa el turno al otro lado": "After each turn, pass to the other side", "Alternar turno": "Alternate turns",
    "Lado A: hablar": "Side A: talk", "Lado B: hablar": "Side B: talk", "Listo para empezar": "Ready to start",
    "Iniciar conversación": "Start conversation", "Detener sesión": "Stop session",
    "Pulsa iniciar, permite el micrófono y habla cuando tu lado esté activo.": "Press start, allow the microphone and speak when your side is active.",
    "Pulsa iniciar y mantén pulsado el botón del lado que habla; al soltar se traduce.": "Press start and hold the speaking side's button; releasing it translates.",
    "Conversación": "Conversation", "Limpiar": "Clear", "La conversación aparecerá aquí.": "The conversation will appear here.",
    "Un lado habla, el otro escucha la voz traducida. Si activas los subtítulos, verás también el texto de cada turno.":
        "One side speaks, the other hears the translated voice. With subtitles on, you also see each turn's text.",
    "Ruta de audio": "Audio route", "Dispositivos": "Devices", "Micrófono": "Microphone", "sin permiso": "no permission",
    "Captura y VAD": "Capture and VAD", "en espera": "idle", "Traducción": "Translation",
    "Altavoz": "Speaker", "salida del sistema": "system output", "Turnos": "Turns", "Última latencia": "Last latency",
    "Micrófono del navegador": "Browser microphone", "Sistema / predeterminado": "System / default", "Salida del navegador": "Browser output",
    "Traducción de texto": "Text translation",
    "Origen": "Source", "Intercambiar idiomas de texto": "Swap text languages", "Destino": "Target",
    "Escribe aquí el texto que quieres traducir…": "Type the text you want to translate…", "Texto original": "Original text",
    "0 caracteres": "0 characters", "{0} caracteres": "{0} characters", "Traducir": "Translate",
    "La traducción aparecerá aquí.": "The translation will appear here.", "Voz": "Voice",
    "Escuchar": "Listen", "Copiar": "Copy",
    "Audio → texto / audio": "Audio → text / audio", "Elige un audio o arrástralo aquí": "Choose an audio file or drop it here",
    "WAV, MP3, M4A, OGG, FLAC o WebM": "WAV, MP3, M4A, OGG, FLAC or WebM", "Idioma origen": "Source language",
    "Idioma destino": "Target language", "Transcribir": "Transcribe",
    "Resultado": "Result", "Texto → voz": "Text → speech", "Texto a sintetizar": "Text to synthesize",
    "Escribe una frase para escucharla con la voz del modelo…": "Type a sentence to hear it in the model's voice…",
    "Idioma": "Language", "Generar voz": "Generate speech",
    "No se pudo leer la configuración: {0}": "Could not read the settings: {0}",
    "Dispositivo guardado (no disponible)": "Saved device (unavailable)",
    "No se pudo guardar el idioma: {0}": "Could not save the language: {0}",
    "Idiomas y voces intercambiados": "Languages and voices swapped", "No se pudo intercambiar: {0}": "Could not swap: {0}",
    "No se pudo guardar: {0}": "Could not save: {0}",
    "No se pudieron listar los dispositivos: {0}": "Could not list the devices: {0}",
    "Este navegador no permite elegir salida; se usará la del sistema.": "This browser cannot choose an output; the system one will be used.",
    "Inicia la sesión para hablar": "Start the session to talk", "Traduciendo…": "Translating…",
    "Preparando respuesta": "Preparing response", "Traduciendo turno de {0}…": "Translating {0}'s turn…",
    "Turno enviado": "Turn sent", "Reproduciendo · {0}": "Playing · {0}", "Escucha {0} · {1}": "{0} listens · {1}",
    "Grabando… suelta para enviar": "Recording… release to send", "Escuchando…": "Listening…", "Habla {0} · {1}": "{0} speaking · {1}",
    "Mantén pulsado para hablar": "Hold to talk", "Siguiente turno": "Next turn",
    "Turno de {0} · mantén pulsado": "{0}'s turn · hold", "Cuando quieras": "Whenever you like",
    "Turno de {0} · escuchando": "{0}'s turn · listening", "abierto · permiso concedido": "open · permission granted",
    "turno completado": "turn completed", "en pausa mientras suena el audio": "paused while audio plays",
    "grabando voz": "recording speech", "esperando pulsación": "waiting for press", "voz detectada": "speech detected",
    "escuchando el turno activo": "listening to the active turn",
    "transcribiendo, traduciendo y sintetizando en local": "transcribing, translating and synthesizing locally",
    "falló el último turno": "last turn failed", "traducción recibida": "translation received", "sonando en {0}": "playing in {0}",
    "salida seleccionada": "selected output", "este navegador no permite capturar micrófono": "this browser cannot capture the microphone",
    "No se encontró el micrófono guardado; usando el predeterminado.": "Saved microphone not found; using the default.",
    "este navegador no soporta Web Audio": "this browser does not support Web Audio", "El micrófono se desconectó.": "The microphone was disconnected.",
    "No se pudo usar la salida elegida: {0}": "Could not use the chosen output: {0}",
    "No se pudo reproducir el audio: {0}": "Could not play the audio: {0}",
    "Espera a que termine la traducción actual.": "Wait for the current translation to finish.",
    "No se detectó voz suficiente; mantén pulsado mientras hablas.": "Not enough speech detected; hold while you speak.",
    "No se pudo abrir el micrófono: {0}": "Could not open the microphone: {0}",
    "No se pudo traducir el turno: {0}": "Could not translate the turn: {0}",
    "El navegador no pudo reproducir el audio; pulsa reproducir en el turno.": "The browser could not play the audio; press play on the turn.",
    "Transcribiendo…": "Transcribing…",
    "No se pudo transcribir: {0}": "Could not transcribe: {0}", "Reproducir de nuevo": "Play again",
    "Reproducir de nuevo este turno": "Play this turn again", "Original · {0}": "Original · {0}", "Traducción · {0}": "Translation · {0}",
    "Termina el turno actual antes de reproducir otro.": "Finish the current turn before playing another.",
    "Audio traducido · subtítulos desactivados": "Translated audio · subtitles off",
    "Espera a que termine el audio o detén la sesión.": "Wait for the audio to finish or stop the session.",
    "Espera a que termine el turno actual.": "Wait for the current turn to finish.",
    "Traducción copiada": "Translation copied", "No se pudo copiar: {0}": "Could not copy: {0}",
    "No se pudo sintetizar la voz: {0}": "Could not synthesize speech: {0}", "Escribe un texto para traducir.": "Type a text to translate.",
    "No se pudo traducir: {0}": "Could not translate: {0}",
    "(sin texto)": "(no text)", "Error al transcribir": "Transcription failed",
    "Traduciendo voz…": "Translating speech…",
    "Error al traducir voz": "Speech translation failed",
    "No se pudo traducir la voz: {0}": "Could not translate the speech: {0}", "Escribe un texto para sintetizar.": "Type a text to synthesize.",
    "Generando voz…": "Generating speech…",
    "No se pudo generar la voz: {0}": "Could not generate speech: {0}", "No se pudo cargar la interfaz: {0}": "Could not load the interface: {0}",
    "Audio": "Audio",
    "Conversación terminada.": "Conversation ended.",
    "Detén el puente de la llamada antes: usan el mismo micrófono.": "Stop the call bridge first: they use the same microphone.",
    "Elige un audio": "Choose an audio file",
    "Habla cuando quieras.": "Speak whenever you like.",
    "Herramientas — Seamless Driver": "Tools — Seamless Driver",
    "No se puede leer el micrófono.": "Cannot read the microphone.",
    "Pulsa iniciar y habla cuando tu lado esté activo.": "Press start and speak when your side is active.",
    "Pulsa otra vez para enviar.": "Press again to send.",
    "Pulsa un lado para hablar y vuelve a pulsarlo para enviar.": "Press a side to talk and press it again to send.",
    "Terminar conversación": "End conversation",
    "Volver a reproducir": "Play again",
    # motores locales
    "25 idiomas europeos, y reconoce cuál hablas. El más rápido.": "25 European languages, and it detects which one you speak. The fastest.",
    "Casi cualquier idioma, y lee tu vocabulario. El más preciso y el más lento.": "Almost any language, and it reads your vocabulary. The most accurate and the slowest.",
    "Casi cualquier idioma. Ligero y menos preciso.": "Almost any language. Light and less accurate.",
    "8 idiomas europeos. Usa mucha menos memoria que Parakeet, pero se equivoca más.":
        "8 European languages. Uses much less memory than Parakeet, but makes more mistakes.",
    "Usa los modelos que ya tengas en la app Hex. Si falla, se usa otro motor instalado.": "Uses the models you already have in the Hex app. If it fails, another installed engine is used.",
    "Clonar textos con OpenVoice": "Clone text with OpenVoice",
    "Lee cualquier texto con la grabación de referencia de arriba (más de 5 segundos de voz). No cambia las llamadas. Idiomas: {0}.":
        "Reads any text using the reference recording above (more than 5 seconds of speech). It does not change calls. Languages: {0}.",
    "OpenVoice no está instalado. Repite la instalación con --with-openvoice.": "OpenVoice is not installed. Run the installer again with --with-openvoice.",
    "Abrir": "Open",
    "Leer con mi voz (OpenVoice)": "Read with my voice (OpenVoice)",
    "Usa la grabación de referencia de Ajustes. Idiomas: {0}. La primera vez tarda más.":
        "Uses the reference recording from Settings. Languages: {0}. The first time takes longer.",
    "Velocidad": "Speed",
    "OpenVoice no tiene instalado ese idioma.": "OpenVoice does not have that language installed.",
    "Elige antes una grabación de referencia en Ajustes.": "First choose a reference recording in Settings.",
    "Modelo de Hex": "Hex model",
    "Solo se muestran los que ya has descargado en Hex.": "Only the ones you have already downloaded in Hex are shown.",
    "El elegido en Hex": "The one selected in Hex",
    "No se pudo usar Hex: {0}": "Hex could not be used: {0}",
    "no está abierto ni instalado.": "it is neither running nor installed.",
    "no se pudo iniciar.": "it could not be started.",
    "no responde.": "it is not responding.",
    "tardó demasiado en responder.": "it took too long to respond.",
    "está ocupado con otro audio.": "it is busy with other audio.",
    "esta versión de Hex no es compatible.": "this version of Hex is not supported.",
    "no tiene ningún modelo descargado para este idioma.": "it has no downloaded model for this language.",
    "Solo español ↔ inglés.": "Spanish ↔ English only.",
    "Todos los idiomas instalados, pasando por el inglés.": "All installed languages, going through English.",
    "Una voz por idioma. Muy ligero.": "One voice per language. Very light.",
    "9 idiomas, varias voces y puede imitar la tuya.": "9 languages, several voices, and it can imitate yours.",
    "No está instalado.": "Not installed.",
    "Automática": "Automatic",
    "Motores": "Engines",
    "Reconocimiento de voz": "Speech recognition",
    "El lado A eres tú y el lado B es la persona remota. Para añadir idiomas repite la instalación con --languages.": "Side A is you and side B is the remote person. To add languages, run the installer again with --languages.",
    "En uso: {0}": "In use: {0}",
    "Faltan modelos": "Models missing",
    "Motores instalados: {0}": "Installed engines: {0}",
    "Idiomas instalados: {0}": "Installed languages: {0}",
    "Lee lo que oyes tú.": "Reads what you hear.",
    "Lee lo que oye la persona remota.": "Reads what the remote person hears.",
    "Mostrar el texto original y traducido de cada turno.": "Show the original and translated text of each turn.",
    "Motores locales": "Local engines",
    "Motores locales: comprobando…": "Local engines: checking…",
    "Motores locales: sin comprobar": "Local engines: not checked",
    "NeuTTS Mini imita tu voz a partir de una grabación. Solo la oye la persona remota; si no es posible, se usa la voz normal.": "NeuTTS Mini imitates your voice from a recording. Only the remote person hears it; if that is not possible, the normal voice is used.",
    "Procesar mientras continúa la conversación.": "Process while the conversation goes on.",
    "Puente de voz manos libres para llamadas. Traduce la conversación en ambos sentidos con modelos que funcionan en este equipo, sin conexión.": "Hands-free voice bridge for calls. It translates the conversation both ways with models that run on this computer, offline.",
    "Nombres y marcas, separados por comas": "Names and brands, separated by commas",
    "Vocabulario para Whisper": "Vocabulary for Whisper",
    "Vocabulario para Whisper (nombres y marcas, separados por comas)": "Vocabulary for Whisper (names and brands, separated by commas)",
    "Se rellena solo; corrígelo si hay errores": "Filled in automatically; correct any mistakes",
    "Texto exacto de la grabación": "Exact text of the recording",
    "WAV de 3 a 20 segundos, mejor de 5 a 8, en tu idioma y sin ruido.": "WAV of 3 to 20 seconds, ideally 5 to 8, in your language and without noise.",
    "Todo se procesa en este equipo, sin conexión. Para añadir idiomas o motores, repite la instalación; por ejemplo: ./install.sh --languages spa,eng,fra": "Everything is processed on this computer, offline. To add languages or engines, run the installer again; for example: ./install.sh --languages spa,eng,fra",
    "Todos funcionan en este equipo. Si el elegido no admite un idioma, se usa otro que esté instalado.": "All of them run on this computer. If the chosen one does not support a language, another installed one is used.",
    "Traduce un texto en este equipo con el motor elegido en Ajustes.": "Translate a text on this computer with the engine chosen in Settings.",
    "Transcribe o traduce un audio que ya tengas, o convierte un texto en voz.": "Transcribe or translate audio you already have, or turn text into speech.",
    "Traducir voz": "Translate speech",
    "Transcripción · {0} ms": "Transcription · {0} ms",
    "Voz traducida · {0} ms": "Translated speech · {0} ms",
    "Voz lista en {0} · {1} ms": "Speech ready in {0} · {1} ms",
    "{0} · no instalado": "{0} · not installed",
    "Versión 3.2.0": "Version 3.2.0",
}

# Icono Adwaita simbólico (sin el sufijo) de cada botón, fila o título.
ICONS: dict[str, str] = {
    "Iniciar puente": "media-playback-start", "Detener puente": "media-playback-stop",
    "Limpiar historial": "user-trash", "Limpiar": "user-trash",
    "Actualizar dispositivos": "view-refresh",
    "Elegir WAV…": "document-open", "Probar mi voz": "audio-speakers",
    "Apagar micrófono": "microphone-sensitivity-high", "Encender micrófono": "microphone-disabled",
    "Traducir": "mail-send", "Copiar": "edit-copy", "Escuchar": "audio-speakers",
    "Transcribir": "format-justify-left",
    "Generar voz": "audio-speakers", "Cerrar": "window-close",
    "Conversación en este equipo": "system-users", "Traducir texto": "accessories-dictionary",
    "Archivos y voz": "folder-music", "Acerca de Seamless Driver": "help-about", "Salir de la interfaz": "application-exit",
    "Cómo usarlo en tu llamada": "dialog-information", "Historial de la llamada": "document-open-recent",
    "Consejo para GNOME Wayland": "dialog-information", "Ventana flotante": "dialog-information",
    "Servicio local": "system-run", "Dispositivos virtuales de PipeWire": "audio-card",
    "Dispositivos virtuales": "audio-card",
    "Dispositivos físicos detectados": "audio-input-microphone",
    "Ventana flotante de subtítulos": "focus-windows",
    "Idioma del lado A (tú)": "avatar-default", "Idioma del lado B (persona remota)": "system-users",
    "Voz del lado A": "audio-speakers", "Voz del lado B": "audio-speakers",
    "Mejorar lo que digo": "document-edit", "Traducción por fragmentos": "view-list", "Modo simultáneo": "power-profile-performance", "Duración máxima del fragmento": "preferences-system-time",
    "Pausa entre fragmentos": "media-playback-pause", "Usar mi voz al traducir hacia la llamada": "avatar-default",
    "Grabación de referencia": "media-record", "Si habláis a la vez": "system-users",
    "Micrófono físico": "audio-input-microphone", "Auriculares o altavoz de salida": "audio-headphones",
    "Umbral VAD del micrófono": "audio-input-microphone", "Umbral VAD de la llamada": "call-start",
    "Silencio para cerrar frase": "audio-volume-muted", "Duración mínima de voz": "preferences-system-time",
    "Duración máxima por turno": "preferences-system-time",
    "Generar subtítulos": "format-justify-left", "Turnos automáticos": "media-playlist-repeat",
    "Estado": "object-select", "Idioma de la interfaz": "preferences-desktop-locale",
    # motores locales
    "Motores locales": "power-profile-performance",
    "Traducir voz": "media-playback-start",
    "Reconocimiento de voz": "audio-input-microphone",
    "Traducción": "accessories-dictionary",
    "Voz": "audio-speakers",
    "Texto exacto de la grabación": "text-x-generic",
    "Clonar textos con OpenVoice": "avatar-default",
    "Modelo de Hex": "audio-input-microphone",
    "Vocabulario para Whisper": "text-x-generic",
    "Vocabulario para Whisper (nombres y marcas, separados por comas)": "text-x-generic",
}

_language = "es"


def resolve(setting: str) -> str:
    """«auto» sigue el idioma del sistema; cualquier idioma que no sea español usa inglés."""
    if setting in ("es", "en"):
        return setting
    system = (os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES")
              or os.environ.get("LANG") or locale.getlocale()[0] or "")
    return "es" if system.lower().startswith(("es", "spanish")) else "en"


def set_language(setting: str) -> str:
    global _language
    _language = resolve(setting)
    return _language


def current() -> str:
    return _language


def _(text: str, *values: object) -> str:
    result = EN.get(text, text) if _language == "en" else text
    return result.format(*values) if values else result


def notice(text: str) -> str:
    """Traduce un aviso del servicio: la frase entera o «encabezado: motivo»."""
    if text in EN or ": " not in text:
        return _(text)
    head, reason = text.split(": ", 1)
    return _(head + ": {0}", notice(reason))


def _fold(text: str) -> str:
    plain = unicodedata.normalize("NFD", text)
    return "".join(c for c in plain if not unicodedata.combining(c)).casefold().strip()


def matches(labels: list[str], query: str) -> list[int]:
    """Índices que coinciden, del mejor al peor: código, comienzo, palabra, contenido."""
    wanted = _fold(query)
    if not wanted:
        return list(range(len(labels)))
    found = []
    for index, label in enumerate(labels):
        text = _fold(label)
        words = "".join(c if c.isalnum() else " " for c in text).split()
        if text.endswith(f"({wanted})"):
            rank = 0
        elif text.startswith(wanted):
            rank = 1
        elif any(word.startswith(wanted) for word in words):
            rank = 2
        elif wanted in text:
            rank = 3
        else:
            continue
        found.append((rank, index))
    return [index for _rank, index in sorted(found)]
