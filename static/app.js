(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const t = window.I18n.t;
  const LANG_RE = /^[a-zA-Z][a-zA-Z0-9_-]{1,11}$/;

  function pipelineTag(value) {
    if (value === "local") return "Local";
    if (value === "cascade") return t("Cascada");
    return "S2ST";
  }

  const FALLBACK_CONFIG = {
    base_url: "http://127.0.0.1:8081",
    api_key: "",
    language_a: "spa",
    language_b: "eng",
    speaker_a: 0,
    speaker_b: 1,
    pipeline: "local",
    fallback: true,
    subtitles: true,
    timeout_s: 120,
    vad_threshold: 0.018,
    silence_ms: 700,
    min_utterance_ms: 350,
    max_utterance_ms: 12000,
    auto_turn: true,
    input_device: "",
    output_device: "",
  };

  let config = { ...FALLBACK_CONFIG };
  let endpointSpec = null; // funciones, formatos y perfiles que publica el servidor
  let textEndpoint = "translate";
  let selectedFile = null;
  let previewPlayback = null;
  let currentPlayback = null;
  let toastTimer = null;
  let sinkWarningShown = false;

  const convo = {
    mode: "hands-free",
    activeSide: "a",
    sessionRunning: false,
    micReady: false,
    capturing: false,
    capturingSide: null,
    processing: false,
    processingSide: null,
    playing: false,
    playingSide: null,
    playingLang: null,
    pttHold: false,
    pttSide: null,
    chunks: [],
    preRoll: [],
    lastSpeechIndex: 0,
    utteranceMs: 0,
    silenceMs: 0,
    frameMs: 85,
    cooldownUntil: 0,
    sessionEpoch: 0,
    turnsCount: 0,
    lastLatencyMs: null,
    lastError: null,
    audioCtx: null,
    micStream: null,
    sourceNode: null,
    processorNode: null,
    sinkNode: null,
  };

  // ------------------------------------------------------------- utilidades

  function languageLabel(code) {
    const key = String(code || "").toLowerCase();
    return namesEs[key] || englishNames[key] || key.toUpperCase() || "—";
  }

  function normalizeLang(value) {
    return String(value || "").trim().toLowerCase();
  }

  function svgIcon(id) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", `#${id}`);
    svg.appendChild(use);
    return svg;
  }

  function makeEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function showToast(message, tone = "") {
    const toast = $("toast");
    toast.textContent = message;
    toast.className = "toast" + (tone ? ` is-${tone}` : "");
    toast.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toast.hidden = true;
    }, tone === "error" ? 6500 : 3800);
  }

  async function responseError(res) {
    let message = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data && data.error) message = data.error;
    } catch (_) {
      try {
        const text = await res.text();
        if (text) message = text.slice(0, 300);
      } catch (_) { /* sin cuerpo */ }
    }
    return new Error(message);
  }

  function setButtonBusy(button, busy, label) {
    button.disabled = busy || button.dataset.forceDisabled === "1";
    button.classList.toggle("is-busy", busy);
    if (label) {
      const span = button.querySelector("span");
      if (span) span.textContent = label;
    }
  }

  // ------------------------------------------------------------ configuración

  async function loadConfig() {
    try {
      const res = await fetch("/api/config", { cache: "no-store" });
      if (!res.ok) throw await responseError(res);
      const data = await res.json();
      config = { ...FALLBACK_CONFIG, ...(data.config || {}) };
    } catch (err) {
      config = { ...FALLBACK_CONFIG };
      showToast(t("No se pudo leer la configuración: {0}", err.message), "error");
    }
    applyConfigToUI();
  }

  async function persistConfig(patch, options = {}) {
    const res = await fetch("/api/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    if (!res.ok) throw await responseError(res);
    const data = await res.json();
    config = { ...FALLBACK_CONFIG, ...(data.config || {}) };
    applyConfigToUI();
    if (options.toast) showToast(options.toast, "success");
    return config;
  }
  function setSelectValue(id, value) {
    const select = $(id);
    if (!select) return;
    const exists = Array.from(select.options).some((opt) => opt.value === value);
    if (!exists && value) {
      const opt = document.createElement("option");
      opt.value = value;
      opt.textContent = t("Dispositivo guardado (no disponible)");
      select.appendChild(opt);
    }
    select.value = value || "";
  }

  function updateLanguageLabels() {
    const a = config.language_a;
    const b = config.language_b;
    $("padLangA").textContent = a;
    $("padLangB").textContent = b;
    $("padNameA").textContent = languageLabel(a);
    $("padNameB").textContent = languageLabel(b);
    const route = $("turnRoute");
    route.replaceChildren(
      makeEl("span", "", a),
      svgIcon("i-arrow"),
      makeEl("span", "", b)
    );
  }

  async function commitDeckLanguages() {
    const a = normalizeLang($("langA").value);
    const b = normalizeLang($("langB").value);
    if (!LANG_RE.test(a) || !LANG_RE.test(b)) {
      showToast(t("Usa códigos de idioma como spa, eng o fra."), "error");
      $("langA").value = config.language_a;
      $("langB").value = config.language_b;
      return;
    }
    if (a === config.language_a && b === config.language_b) {
      $("langA").value = a;
      $("langB").value = b;
      return;
    }
    try {
      await persistConfig({ language_a: a, language_b: b });
    } catch (err) {
      showToast(t("No se pudo guardar el idioma: {0}", err.message), "error");
      $("langA").value = config.language_a;
      $("langB").value = config.language_b;
    }
  }

  async function swapDeckLanguages() {
    if (convo.sessionRunning) stopSession();
    const swap = {
      language_a: config.language_b,
      language_b: config.language_a,
      speaker_a: config.speaker_b,
      speaker_b: config.speaker_a,
    };
    try {
      await persistConfig(swap, { toast: t("Idiomas y voces intercambiados") });
    } catch (err) {
      showToast(t("No se pudo intercambiar: {0}", err.message), "error");
    }
  }
  function bindDeckOptions() {
    document.querySelectorAll(".seg-btn[data-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (convo.mode === btn.dataset.mode) return;
        if (convo.sessionRunning) stopSession();
        convo.mode = btn.dataset.mode;
        updateModeUI();
        updateSessionUI();
        updateRouteUI();
      });
    });

    $("autoTurnToggle").addEventListener("change", async (event) => {
      const value = event.target.checked;
      try {
        await persistConfig({ auto_turn: value });
      } catch (err) {
        event.target.checked = config.auto_turn;
        showToast(t("No se pudo guardar: {0}", err.message), "error");
      }
    });

    $("langA").addEventListener("change", commitDeckLanguages);
    $("langB").addEventListener("change", commitDeckLanguages);
    $("swapLangs").addEventListener("click", swapDeckLanguages);
    ["langA", "langB"].forEach((id) => {
      $(id).addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          $(id).blur();
        }
      });
    });

  }

  // ------------------------------------------------------------- dispositivos

  async function refreshDevices(showToastOnError) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      populateDeviceSelect("setInputDevice", devices.filter((d) => d.kind === "audioinput"), t("Micrófono"), config.input_device);
      populateDeviceSelect("setOutputDevice", devices.filter((d) => d.kind === "audiooutput"), t("Altavoz"), config.output_device);
    } catch (err) {
      if (showToastOnError) showToast(t("No se pudieron listar los dispositivos: {0}", err.message), "error");
    }
  }

  function populateDeviceSelect(id, devices, fallbackPrefix, configuredValue) {
    const select = $(id);
    const current = select.value;
    const wanted = current || configuredValue || "";
    select.replaceChildren();
    const defaultOpt = document.createElement("option");
    defaultOpt.value = "";
    defaultOpt.textContent = t("Sistema / predeterminado");
    select.appendChild(defaultOpt);
    devices.forEach((device, index) => {
      const opt = document.createElement("option");
      opt.value = device.deviceId;
      opt.textContent = device.label || `${fallbackPrefix} ${index + 1}`;
      select.appendChild(opt);
    });
    setSelectValue(id, wanted);
    if (id === "setOutputDevice" && devices.length && typeof HTMLMediaElement.prototype.setSinkId !== "function") {
      const note = select.parentElement && select.parentElement.querySelector("small");
      if (note) note.textContent = t("Este navegador no permite elegir salida; se usará la del sistema.");
    }
  }

  // -------------------------------------------------------------- conversación

  function updateModeUI() {
    document.querySelectorAll(".seg-btn[data-mode]").forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.mode === convo.mode);
    });
    const caption = $("deckCaption");
    if (convo.mode === "hands-free") {
      caption.textContent = t("Pulsa iniciar, permite el micrófono y habla cuando tu lado esté activo.");
    } else {
      caption.textContent = t("Pulsa iniciar y mantén pulsado el botón del lado que habla; al soltar se traduce.");
    }
  }

  function otherSide(side) {
    return side === "a" ? "b" : "a";
  }

  function sideLang(side) {
    return side === "a" ? config.language_a : config.language_b;
  }

  function setPadLevel(side, level) {
    const pad = side === "a" ? $("padA") : $("padB");
    pad.style.setProperty("--level", Math.max(0, Math.min(1, level)).toFixed(2));
  }

  function clearCaptureBuffers() {
    convo.chunks = [];
    convo.preRoll = [];
    convo.lastSpeechIndex = 0;
    convo.utteranceMs = 0;
    convo.silenceMs = 0;
    convo.capturing = false;
    convo.capturingSide = null;
    setPadLevel("a", 0);
    setPadLevel("b", 0);
  }

  function resetTurnBuffers() {
    clearCaptureBuffers();
    convo.pttHold = false;
    convo.pttSide = null;
  }

  function updateSessionUI() {
    const running = convo.sessionRunning;
    const btn = $("sessionBtn");
    const btnText = $("sessionBtnText");
    const btnUse = btn.querySelector("use");
    btn.classList.toggle("is-running", running);
    btn.setAttribute("aria-pressed", running ? "true" : "false");
    btnText.textContent = running ? t("Detener sesión") : t("Iniciar conversación");
    if (btnUse) btnUse.setAttribute("href", running ? "#i-stop" : "#i-mic");

    const padA = $("padA");
    const padB = $("padB");
    const hintA = $("padHintA");
    const hintB = $("padHintB");
    [padA, padB].forEach((pad) => pad.classList.remove("is-active", "is-recording", "is-processing", "is-dimmed"));
    hintA.textContent = t("En espera");
    hintB.textContent = t("En espera");

    if (!running) {
      if (convo.mode === "ptt") {
        hintA.textContent = t("Inicia la sesión para hablar");
        hintB.textContent = t("Inicia la sesión para hablar");
      }
      $("turnStatus").textContent = t("Listo para empezar");
      $("turnStatus").dataset.tone = "";
      return;
    }

    const active = convo.activeSide;
    const activePad = active === "a" ? padA : padB;
    const inactivePad = active === "a" ? padB : padA;
    const activeHint = active === "a" ? hintA : hintB;
    const inactiveHint = active === "a" ? hintB : hintA;
    const status = $("turnStatus");
    status.dataset.tone = active;

    if (convo.processing) {
      const side = convo.processingSide || active;
      const pad = side === "a" ? padA : padB;
      pad.classList.add("is-active", "is-processing");
      inactivePad.classList.add("is-dimmed");
      (side === "a" ? hintA : hintB).textContent = t("Traduciendo…");
      (side === "a" ? hintB : hintA).textContent = t("Preparando respuesta");
      status.textContent = t("Traduciendo turno de {0}…", side.toUpperCase());
      return;
    }

    if (convo.playing) {
      const sourceSide = otherSide(convo.playingSide || active);
      const sourcePad = sourceSide === "a" ? padA : padB;
      const targetPad = convo.playingSide === "a" ? padA : padB;
      sourcePad.classList.add("is-dimmed");
      targetPad.classList.add("is-active", "is-recording");
      (sourceSide === "a" ? hintA : hintB).textContent = t("Turno enviado");
      (convo.playingSide === "a" ? hintA : hintB).textContent = t("Reproduciendo · {0}", convo.playingLang || "");
      status.dataset.tone = convo.playingSide === "a" ? "a" : "b";
      status.textContent = t("Escucha {0} · {1}", convo.playingSide === "a" ? "A" : "B", languageLabel(convo.playingLang));
      return;
    }

    if (convo.capturing) {
      activePad.classList.add("is-active", "is-recording");
      inactivePad.classList.add("is-dimmed");
      activeHint.textContent = convo.mode === "ptt" ? t("Grabando… suelta para enviar") : t("Escuchando…");
      inactiveHint.textContent = t("En espera");
      status.textContent = t("Habla {0} · {1}", active.toUpperCase(), languageLabel(sideLang(active)));
      return;
    }

    activePad.classList.add("is-active");
    if (convo.mode === "ptt") {
      inactivePad.classList.add("is-dimmed");
      activeHint.textContent = t("Mantén pulsado para hablar");
      inactiveHint.textContent = t("Siguiente turno");
      status.textContent = t("Turno de {0} · mantén pulsado", active.toUpperCase());
    } else {
      inactivePad.classList.add("is-dimmed");
      activeHint.textContent = t("Cuando quieras");
      inactiveHint.textContent = t("En espera");
      status.textContent = t("Turno de {0} · escuchando", active.toUpperCase());
    }
  }

  function setRouteNode(id, state, text) {
    const node = $(id);
    node.dataset.state = state;
    if (text !== undefined) {
      const small = node.querySelector("small");
      if (small) small.textContent = text;
    }
  }

  function updateRouteUI() {
    const running = convo.sessionRunning;
    setRouteNode("routeMic", running ? "live" : "idle", running ? t("abierto · permiso concedido") : t("sin permiso"));

    if (!running) {
      setRouteNode("routeVad", "idle", t("en espera"));
    } else if (convo.processing) {
      setRouteNode("routeVad", "done", t("turno completado"));
    } else if (convo.playing) {
      setRouteNode("routeVad", "idle", t("en pausa mientras suena el audio"));
    } else if (convo.mode === "ptt") {
      setRouteNode("routeVad", convo.pttHold ? "live" : "live", convo.pttHold ? t("grabando voz") : t("esperando pulsación"));
    } else if (convo.capturing) {
      setRouteNode("routeVad", "live", t("voz detectada"));
    } else {
      setRouteNode("routeVad", "live", t("escuchando el turno activo"));
    }

    const s2stSmall = $("routeS2st").querySelector("small");
    const pipelineIdleText =
      config.pipeline === "local"
        ? "Whisper + Opus-MT + Piper"
        : config.pipeline === "s2st"
          ? "/v1/audio/translations"
          : "ASR → T2TT → TTS";
    const pipelineBusyText =
      config.pipeline === "local"
        ? t("transcribiendo, traduciendo y sintetizando en local")
        : config.pipeline === "s2st"
          ? "enviando a /v1/audio/translations"
          : "ASR → T2TT → TTS en curso";
    if (convo.processing) {
      setRouteNode("routeS2st", "live", pipelineBusyText);
    } else if (convo.lastError) {
      setRouteNode("routeS2st", "error", t("falló el último turno"));
    } else if (convo.playing) {
      setRouteNode("routeS2st", "done", t("traducción recibida"));
    } else if (s2stSmall) {
      setRouteNode("routeS2st", "idle", pipelineIdleText);
    }

    if (convo.playing) {
      setRouteNode("routeSpk", "live", t("sonando en {0}", convo.playingLang || "destino"));
    } else {
      setRouteNode("routeSpk", "idle", config.output_device ? t("salida seleccionada") : t("salida del sistema"));
    }
    updateStats();
  }

  function updateStats() {
    $("statTurns").textContent = String(convo.turnsCount);
    $("statLatency").textContent = convo.lastLatencyMs === null ? "—" : `${(convo.lastLatencyMs / 1000).toFixed(1)} s`;
  }

  // ---------------------------------------------------------- micrófono / audio

  async function ensureMicrophone() {
    if (convo.micReady && convo.audioCtx && convo.audioCtx.state === "running") {
      await convo.audioCtx.resume();
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error(t("este navegador no permite capturar micrófono"));
    }
    releaseMicrophone();
    const baseAudio = {
      channelCount: 1,
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    };
    const deviceId = config.input_device || "";
    let stream;
    try {
      const audio = deviceId ? { ...baseAudio, deviceId: { exact: deviceId } } : baseAudio;
      stream = await navigator.mediaDevices.getUserMedia({ audio, video: false });
    } catch (err) {
      if (deviceId) {
        showToast(t("No se encontró el micrófono guardado; usando el predeterminado."), "error");
        stream = await navigator.mediaDevices.getUserMedia({ audio: baseAudio, video: false });
      } else {
        throw err;
      }
    }
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) {
      stream.getTracks().forEach((track) => track.stop());
      throw new Error(t("este navegador no soporta Web Audio"));
    }
    const ctx = new AudioCtx();
    await ctx.resume();
    const source = ctx.createMediaStreamSource(stream);
    const processor = ctx.createScriptProcessor(4096, 1, 1);
    const sink = ctx.createGain();
    sink.gain.value = 0;
    source.connect(processor);
    processor.connect(sink);
    sink.connect(ctx.destination);
    processor.onaudioprocess = (event) => {
      handleFrame(event.inputBuffer.getChannelData(0));
    };
    convo.audioCtx = ctx;
    convo.micStream = stream;
    convo.sourceNode = source;
    convo.processorNode = processor;
    convo.sinkNode = sink;
    convo.frameMs = (4096 / ctx.sampleRate) * 1000;
    convo.micReady = true;
    stream.getAudioTracks().forEach((track) => {
      track.addEventListener("ended", () => {
        if (convo.micReady) {
          showToast(t("El micrófono se desconectó."), "error");
          stopSession();
        }
      });
    });
    refreshDevices(false);
  }

  function releaseMicrophone() {
    if (convo.processorNode) {
      convo.processorNode.onaudioprocess = null;
      try { convo.processorNode.disconnect(); } catch (_) { /* ya desconectado */ }
    }
    if (convo.sourceNode) {
      try { convo.sourceNode.disconnect(); } catch (_) { /* ya desconectado */ }
    }
    if (convo.sinkNode) {
      try { convo.sinkNode.disconnect(); } catch (_) { /* ya desconectado */ }
    }
    if (convo.micStream) {
      convo.micStream.getTracks().forEach((track) => track.stop());
    }
    if (convo.audioCtx) {
      convo.audioCtx.close().catch(() => {});
    }
    convo.audioCtx = null;
    convo.micStream = null;
    convo.sourceNode = null;
    convo.processorNode = null;
    convo.sinkNode = null;
    convo.micReady = false;
  }

  function applyOutputSink(audio) {
    const id = config.output_device || "";
    if (typeof audio.setSinkId !== "function") return Promise.resolve();
    return audio.setSinkId(id).catch((err) => {
      if (!sinkWarningShown) {
        sinkWarningShown = true;
        showToast(t("No se pudo usar la salida elegida: {0}", err.message), "error");
      }
    });
  }

  function stopPlayback() {
    if (!currentPlayback) return;
    const token = currentPlayback;
    currentPlayback = null;
    token.finish(false);
  }

  function playAudioBlob(blob) {
    stopPlayback();
    const audio = $("player");
    const url = URL.createObjectURL(blob);
    return new Promise((resolve) => {
      let finished = false;
      const token = {
        audio,
        finish(played) {
          if (finished) return;
          finished = true;
          if (currentPlayback === token) currentPlayback = null;
          audio.onended = null;
          audio.onerror = null;
          try { audio.pause(); } catch (_) { /* nada */ }
          audio.removeAttribute("src");
          try { audio.load(); } catch (_) { /* nada */ }
          URL.revokeObjectURL(url);
          resolve(played);
        },
      };
      currentPlayback = token;
      audio.src = url;
      audio.onended = () => token.finish(true);
      audio.onerror = () => token.finish(false);
      applyOutputSink(audio)
        .then(() => audio.play())
        .catch(() => token.finish(false));
    });
  }

  function stopPreview() {
    if (!previewPlayback) return;
    const item = previewPlayback;
    previewPlayback = null;
    try { item.audio.pause(); } catch (_) { /* nada */ }
    if (item.cleanup) item.cleanup();
  }

  function playPreviewBlob(blob, audioElement) {
    if (currentPlayback) stopPlayback();
    stopPreview();
    const element = audioElement || new Audio();
    const url = URL.createObjectURL(blob);
    const item = {
      audio: element,
      cleanup() {
        element.onended = null;
        element.onerror = null;
        URL.revokeObjectURL(url);
      },
    };
    previewPlayback = item;
    element.src = url;
    element.hidden = false;
    element.onended = () => {
      if (previewPlayback === item) previewPlayback = null;
      item.cleanup();
    };
    applyOutputSink(element)
      .then(() => element.play())
      .catch((err) => {
        showToast(t("No se pudo reproducir el audio: {0}", err.message), "error");
      });
  }

  function base64ToBlob(base64, mime) {
    const binary = atob(base64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    return new Blob([bytes], { type: mime || "audio/wav" });
  }

  function rmsOf(samples) {
    let sum = 0;
    for (let i = 0; i < samples.length; i += 1) {
      const value = samples[i];
      sum += value * value;
    }
    return Math.sqrt(sum / Math.max(1, samples.length));
  }

  function encodeWav(chunks, inputRate) {
    const targetRate = 16000;
    const totalFrames = chunks.reduce((total, chunk) => total + chunk.length, 0);
    const outputLength = Math.max(1, Math.floor((totalFrames * targetRate) / inputRate));
    const merged = new Float32Array(totalFrames);
    let offset = 0;
    for (const chunk of chunks) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }
    const samples = new Float32Array(outputLength);
    if (inputRate === targetRate) {
      samples.set(merged.subarray(0, outputLength));
    } else {
      const ratio = inputRate / targetRate;
      for (let i = 0; i < outputLength; i += 1) {
        const pos = i * ratio;
        const idx = Math.floor(pos);
        const frac = pos - idx;
        const first = merged[idx] || 0;
        const second = merged[Math.min(idx + 1, totalFrames - 1)] || 0;
        samples[i] = first + (second - first) * frac;
      }
    }
    const buffer = new ArrayBuffer(44 + outputLength * 2);
    const view = new DataView(buffer);
    const writeText = (start, text) => {
      for (let i = 0; i < text.length; i += 1) view.setUint8(start + i, text.charCodeAt(i));
    };
    writeText(0, "RIFF");
    view.setUint32(4, 36 + outputLength * 2, true);
    writeText(8, "WAVE");
    writeText(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, targetRate, true);
    view.setUint32(28, targetRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeText(36, "data");
    view.setUint32(40, outputLength * 2, true);
    for (let i = 0; i < outputLength; i += 1) {
      const sample = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(44 + i * 2, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
    }
    return new Blob([view], { type: "audio/wav" });
  }

  // ---------------------------------------------------------- captura y turnos

  function pushPreRoll(samples) {
    const maxFrames = Math.max(1, Math.ceil(300 / convo.frameMs));
    convo.preRoll.push(samples);
    while (convo.preRoll.length > maxFrames) convo.preRoll.shift();
  }

  function handleFrame(input) {
    if (!convo.sessionRunning || !convo.micReady) return;
    const samples = new Float32Array(input);
    const rms = rmsOf(samples);
    const level = Math.min(1, rms / 0.12);

    if (convo.mode === "ptt") {
      handlePttFrame(samples, rms, level);
    } else {
      handleHandsFreeFrame(samples, rms, level);
    }
  }

  function handleHandsFreeFrame(samples, rms, level) {
    const now = performance.now();
    if (convo.processing || convo.playing || now < convo.cooldownUntil) {
      setPadLevel(convo.activeSide, 0);
      return;
    }
    const threshold = Number(config.vad_threshold) || 0.018;
    if (!convo.capturing) {
      pushPreRoll(samples);
      setPadLevel(convo.activeSide, 0);
      if (rms >= threshold) {
        convo.capturing = true;
        convo.capturingSide = convo.activeSide;
        convo.chunks = convo.preRoll.slice();
        convo.preRoll = [];
        convo.lastSpeechIndex = convo.chunks.length;
        convo.utteranceMs = convo.chunks.length * convo.frameMs;
        convo.silenceMs = 0;
        updateSessionUI();
        updateRouteUI();
      }
      return;
    }

    convo.chunks.push(samples);
    convo.utteranceMs += convo.frameMs;
    setPadLevel(convo.capturingSide, level);
    if (rms >= threshold * 0.8) {
      convo.lastSpeechIndex = convo.chunks.length;
      convo.silenceMs = 0;
    } else {
      convo.silenceMs += convo.frameMs;
    }
    const speechMs = convo.lastSpeechIndex * convo.frameMs;
    if (convo.silenceMs >= config.silence_ms) {
      if (speechMs >= config.min_utterance_ms) {
        finishHandsFreeUtterance();
      } else {
        clearCaptureBuffers();
        convo.cooldownUntil = now + 120;
        updateSessionUI();
        updateRouteUI();
      }
    } else if (convo.utteranceMs >= config.max_utterance_ms) {
      if (speechMs >= config.min_utterance_ms) {
        finishHandsFreeUtterance();
      } else {
        clearCaptureBuffers();
        updateSessionUI();
        updateRouteUI();
      }
    }
  }

  function finishHandsFreeUtterance() {
    if (!convo.capturing) return;
    const side = convo.capturingSide || convo.activeSide;
    const trimmed = convo.chunks.slice(0, Math.max(1, convo.lastSpeechIndex));
    const durationMs = trimmed.length * convo.frameMs;
    const sampleRate = convo.audioCtx ? convo.audioCtx.sampleRate : 48000;
    clearCaptureBuffers();
    updateRouteUI();
    if (durationMs < config.min_utterance_ms) {
      updateSessionUI();
      return;
    }
    const wav = encodeWav(trimmed, sampleRate);
    submitTurn(wav, side);
  }

  function handlePttFrame(samples, rms, level) {
    if (!convo.pttHold) {
      if (!convo.processing && !convo.playing) {
        pushPreRoll(samples);
        setPadLevel(convo.activeSide, 0);
      }
      return;
    }
    convo.chunks.push(samples);
    convo.utteranceMs += convo.frameMs;
    setPadLevel(convo.pttSide, level);
    const threshold = Number(config.vad_threshold) || 0.018;
    if (rms >= threshold * 0.7) convo.lastSpeechIndex = convo.chunks.length;
    if (convo.utteranceMs >= config.max_utterance_ms) {
      stopPttCapture(convo.pttSide);
    }
  }

  function startPttCapture(side) {
    if (convo.mode !== "ptt") return;
    if (!convo.sessionRunning) {
      startSession(side);
      return;
    }
    if (convo.processing) {
      showToast(t("Espera a que termine la traducción actual."), "error");
      return;
    }
    if (convo.pttHold) return;
    if (convo.playing || currentPlayback) {
      stopPlayback();
      convo.playing = false;
      convo.playingSide = null;
      convo.playingLang = null;
    }
    convo.activeSide = side;
    convo.pttHold = true;
    convo.pttSide = side;
    convo.capturing = true;
    convo.capturingSide = side;
    convo.chunks = convo.preRoll.slice();
    convo.preRoll = [];
    convo.lastSpeechIndex = convo.chunks.length;
    convo.utteranceMs = convo.chunks.length * convo.frameMs;
    convo.silenceMs = 0;
    convo.lastError = null;
    updateSessionUI();
    updateRouteUI();
  }

  function cancelPttCapture() {
    if (!convo.pttHold) return;
    convo.pttHold = false;
    convo.pttSide = null;
    clearCaptureBuffers();
    updateSessionUI();
    updateRouteUI();
  }

  function stopPttCapture(side) {
    if (!convo.pttHold || (side && convo.pttSide !== side)) return;
    const capturedSide = convo.pttSide || convo.activeSide;
    const chunks = convo.lastSpeechIndex > 0
      ? convo.chunks.slice(0, convo.lastSpeechIndex)
      : convo.chunks.slice();
    const durationMs = chunks.length * convo.frameMs;
    const speechMs = convo.lastSpeechIndex * convo.frameMs;
    const sampleRate = convo.audioCtx ? convo.audioCtx.sampleRate : 48000;
    convo.pttHold = false;
    convo.pttSide = null;
    clearCaptureBuffers();
    if (speechMs < Math.min(180, config.min_utterance_ms) || durationMs < 120) {
      updateSessionUI();
      updateRouteUI();
      showToast(t("No se detectó voz suficiente; mantén pulsado mientras hablas."), "error");
      return;
    }
    const wav = encodeWav(chunks, sampleRate);
    submitTurn(wav, capturedSide);
  }

  async function startSession(initialSide = "a") {
    if (convo.sessionRunning) return;
    stopPreview();
    if (currentPlayback) stopPlayback();
    const btn = $("sessionBtn");
    btn.disabled = true;
    try {
      await ensureMicrophone();
    } catch (err) {
      btn.disabled = false;
      showToast(t("No se pudo abrir el micrófono: {0}", err.message), "error");
      return;
    }
    btn.disabled = false;
    convo.sessionEpoch += 1;
    convo.sessionRunning = true;
    convo.activeSide = initialSide === "b" ? "b" : "a";
    convo.processing = false;
    convo.processingSide = null;
    convo.playing = false;
    convo.playingSide = null;
    convo.playingLang = null;
    convo.lastError = null;
    convo.cooldownUntil = performance.now() + 180;
    clearCaptureBuffers();
    updateSessionUI();
    updateRouteUI();
  }

  function stopSession() {
    if (!convo.sessionRunning && !convo.micReady) return;
    convo.sessionEpoch += 1;
    convo.sessionRunning = false;
    convo.processing = false;
    convo.processingSide = null;
    convo.playing = false;
    convo.playingSide = null;
    convo.playingLang = null;
    resetTurnBuffers();
    stopPlayback();
    releaseMicrophone();
    updateSessionUI();
    updateRouteUI();
  }

  async function submitTurn(blob, side) {
    if (!convo.sessionRunning) return;
    const epoch = convo.sessionEpoch;
    convo.processing = true;
    convo.processingSide = side;
    convo.lastError = null;
    convo.preRoll = [];
    setPadLevel(side, 0);
    updateSessionUI();
    updateRouteUI();

    const direction = side === "a" ? "a2b" : "b2a";
    const sourceLang = sideLang(side);
    const targetLang = sideLang(otherSide(side));
    const targetSide = otherSide(side);
    let data;
    try {
      const res = await fetch(`/api/conversation/turn?direction=${direction}`, {
        method: "POST",
        headers: { "Content-Type": "audio/wav" },
        body: blob,
      });
      if (!res.ok) throw await responseError(res);
      data = await res.json();
    } catch (err) {
      if (epoch !== convo.sessionEpoch) return;
      convo.processing = false;
      convo.processingSide = null;
      convo.lastError = err.message;
      convo.cooldownUntil = performance.now() + 300;
      updateSessionUI();
      updateRouteUI();
      showToast(t("No se pudo traducir el turno: {0}", err.message), "error");
      return;
    }
    if (epoch !== convo.sessionEpoch) return;

    convo.processing = false;
    convo.processingSide = null;
    convo.turnsCount += 1;
    convo.lastLatencyMs = data.latency_ms || null;
    updateStats();

    const audioBlob = base64ToBlob(data.audio_base64, data.audio_mime || "audio/wav");
    const entry = addTurnEntry({
      side,
      targetSide,
      sourceLang,
      targetLang,
      data,
      blob: audioBlob,
    });

    if (data.needs_transcript && config.subtitles) {
      fetchTranscript(entry, blob, sourceLang, targetLang, data.translated_text);
    }
    if (Array.isArray(data.warnings) && data.warnings.length) {
      entry.showWarnings(data.warnings);
      showToast(data.warnings[0], "error");
    }

    convo.playing = true;
    convo.playingSide = targetSide;
    convo.playingLang = targetLang;
    updateSessionUI();
    updateRouteUI();
    const played = await playAudioBlob(audioBlob);
    if (epoch !== convo.sessionEpoch) return;
    if (!convo.playing) return; // interrumpido por pulsar-y-hablar u otra reproducción
    convo.playing = false;
    convo.playingSide = null;
    convo.playingLang = null;
    if (!played) showToast(t("El navegador no pudo reproducir el audio; pulsa reproducir en el turno."), "error");
    convo.activeSide = config.auto_turn ? targetSide : side;
    convo.cooldownUntil = performance.now() + 260;
    resetTurnBuffers();
    updateSessionUI();
    updateRouteUI();
  }

  async function fetchTranscript(entry, audioBlob, sourceLang, targetLang, translatedText = "") {
    const params = new URLSearchParams({ source_lang: sourceLang, target_lang: targetLang });
    if (translatedText) params.set("translated_text", translatedText);
    entry.setOriginalText(t("Transcribiendo…"), true);
    entry.setTranslatedText(t("Traduciendo…"), true);
    try {
      const res = await fetch(`/api/conversation/transcript?${params}`, {
        method: "POST",
        headers: { "Content-Type": "audio/wav" },
        body: audioBlob,
      });
      if (!res.ok) throw await responseError(res);
      const data = await res.json();
      entry.setOriginalText(data.source_text || t("(sin voz detectada)"), !data.source_text);
      entry.setTranslatedText(data.translated_text || t("(sin traducción)"), !data.translated_text);
    } catch (err) {
      entry.setOriginalText(t("No se pudo transcribir: {0}", err.message), true);
      entry.translatedBlock.hidden = true;
    }
  }

  function addTurnEntry({ side, targetSide, sourceLang, targetLang, data, blob }) {
    $("emptyTurns").hidden = true;
    const list = $("turns");
    const li = makeEl("li", `turn from-${side}`);

    const head = makeEl("div", "turn-head");
    const badge = makeEl("span", "turn-badge");
    badge.appendChild(makeEl("b", "", side.toUpperCase()));
    badge.appendChild(document.createTextNode(`→ ${targetSide.toUpperCase()}`));
    head.appendChild(badge);
    head.appendChild(makeEl("span", "turn-route-label", `${sourceLang} → ${targetLang}`));

    const meta = makeEl("span", "turn-meta");
    meta.appendChild(makeEl("span", "tag pipeline", pipelineTag(data.pipeline).toUpperCase()));
    if (data.latency_ms) {
      meta.appendChild(makeEl("span", "tag", `${(data.latency_ms / 1000).toFixed(1)} s`));
    }
    const replay = makeEl("button", "replay-btn");
    replay.type = "button";
    replay.title = t("Reproducir de nuevo");
    replay.setAttribute("aria-label", t("Reproducir de nuevo este turno"));
    replay.appendChild(svgIcon("i-play"));
    meta.appendChild(replay);
    head.appendChild(meta);

    const texts = makeEl("div", "turn-texts");
    const originalBlock = makeEl("div", "turn-text-block");
    originalBlock.appendChild(makeEl("span", "turn-text-label", t("Original · {0}", languageLabel(sourceLang))));
    const originalEl = makeEl("p", "turn-text original");
    originalBlock.appendChild(originalEl);

    const translatedBlock = makeEl("div", "turn-text-block");
    translatedBlock.appendChild(makeEl("span", "turn-text-label", t("Traducción · {0}", languageLabel(targetLang))));
    const translatedEl = makeEl("p", "turn-text translated");
    translatedBlock.appendChild(translatedEl);

    texts.appendChild(originalBlock);
    texts.appendChild(translatedBlock);
    li.appendChild(head);
    li.appendChild(texts);
    const warningsEl = makeEl("p", "turn-warnings");
    warningsEl.hidden = true;
    li.appendChild(warningsEl);

    const entry = {
      li,
      originalEl,
      translatedEl,
      originalBlock,
      translatedBlock,
      showWarnings(warnings) {
        warningsEl.textContent = warnings.join(" ");
        warningsEl.hidden = false;
      },
      setOriginalText(text, placeholder) {
        originalEl.textContent = text;
        originalEl.classList.toggle("placeholder", Boolean(placeholder));
      },
      setTranslatedText(text, placeholder) {
        translatedBlock.hidden = false;
        translatedEl.textContent = text;
        translatedEl.classList.toggle("placeholder", Boolean(placeholder));
      },
      async replay() {
        if (!blob) return;
        if (convo.sessionRunning) {
          if (convo.capturing) {
            showToast(t("Termina el turno actual antes de reproducir otro."), "error");
            return;
          }
          if (convo.processing || convo.playing) return;
          const epoch = convo.sessionEpoch;
          convo.playing = true;
          convo.playingSide = targetSide;
          convo.playingLang = targetLang;
          updateSessionUI();
          updateRouteUI();
          await playAudioBlob(blob);
          if (epoch !== convo.sessionEpoch) return;
          if (!convo.playing) return;
          convo.playing = false;
          convo.playingSide = null;
          convo.playingLang = null;
          convo.cooldownUntil = performance.now() + 250;
          updateSessionUI();
          updateRouteUI();
        } else {
          playPreviewBlob(blob);
        }
      },
    };

    if (data.source_text || data.translated_text) {
      entry.setOriginalText(data.source_text || "—", !data.source_text);
      entry.setTranslatedText(data.translated_text || "—", !data.translated_text);
      if (!data.translated_text) entry.translatedEl.hidden = true;
    } else if (config.subtitles) {
      entry.setOriginalText(data.needs_transcript ? t("Transcribiendo…") : "—", true);
      entry.setTranslatedText(data.needs_transcript ? t("Traduciendo…") : "—", true);
    } else {
      originalBlock.hidden = true;
      translatedBlock.hidden = true;
      const note = makeEl("p", "turn-text placeholder", t("Audio traducido · subtítulos desactivados"));
      texts.appendChild(note);
      texts.style.gridTemplateColumns = "1fr";
    }

    replay.addEventListener("click", () => entry.replay());
    list.appendChild(li);
    while (list.children.length > 50) list.removeChild(list.firstElementChild);
    li.scrollIntoView({ block: "nearest", behavior: "smooth" });
    return entry;
  }

  function clearHistory() {
    $("turns").replaceChildren();
    $("emptyTurns").hidden = false;
    convo.turnsCount = 0;
    convo.lastLatencyMs = null;
    updateStats();
  }

  function bindDeck() {
    $("sessionBtn").addEventListener("click", () => {
      if (convo.sessionRunning) stopSession();
      else startSession("a");
    });

    ["padA", "padB"].forEach((id) => {
      const pad = $(id);
      const side = id === "padA" ? "a" : "b";

      pad.addEventListener("click", () => {
        if (convo.mode === "ptt") return;
        if (!convo.sessionRunning) {
          startSession(side);
          return;
        }
        if (convo.processing || convo.playing) {
          if (convo.playing) showToast(t("Espera a que termine el audio o detén la sesión."), "error");
          return;
        }
        if (convo.capturing) {
          if (convo.activeSide === side) return;
          showToast(t("Espera a que termine el turno actual."), "error");
          return;
        }
        if (convo.activeSide !== side) {
          convo.activeSide = side;
          convo.cooldownUntil = performance.now() + 120;
          clearCaptureBuffers();
          updateSessionUI();
          updateRouteUI();
        }
      });

      pad.addEventListener("pointerdown", (event) => {
        if (convo.mode !== "ptt") return;
        if (event.button !== undefined && event.button !== 0) return;
        event.preventDefault();
        try { pad.setPointerCapture(event.pointerId); } catch (_) { /* opcional */ }
        startPttCapture(side);
      });

      const release = (event) => {
        if (convo.mode !== "ptt") return;
        if (event && event.pointerId !== undefined) {
          try {
            if (pad.hasPointerCapture && pad.hasPointerCapture(event.pointerId)) {
              pad.releasePointerCapture(event.pointerId);
            }
          } catch (_) { /* opcional */ }
        }
        if (convo.pttHold && convo.pttSide === side) stopPttCapture(side);
      };
      pad.addEventListener("pointerup", release);
      pad.addEventListener("pointercancel", () => {
        if (convo.pttHold && convo.pttSide === side) cancelPttCapture();
      });
      pad.addEventListener("lostpointercapture", () => {
        if (convo.pttHold && convo.pttSide === side) stopPttCapture(side);
      });
      pad.addEventListener("contextmenu", (event) => event.preventDefault());

      pad.addEventListener("keydown", (event) => {
        if (convo.mode !== "ptt") return;
        if (event.key !== " " && event.key !== "Enter") return;
        event.preventDefault();
        if (event.repeat) return;
        startPttCapture(side);
      });
      pad.addEventListener("keyup", (event) => {
        if (convo.mode !== "ptt") return;
        if (event.key !== " " && event.key !== "Enter") return;
        event.preventDefault();
        if (convo.pttHold && convo.pttSide === side) stopPttCapture(side);
      });
    });

    window.addEventListener("blur", () => {
      if (convo.pttHold) stopPttCapture(convo.pttSide);
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden && convo.sessionRunning) stopSession();
    });
    $("clearHistory").addEventListener("click", clearHistory);
  }

  // ------------------------------------------------------------------ texto

  function bindText() {
    document.querySelectorAll(".seg-btn[data-endpoint]").forEach((btn) => {
      btn.addEventListener("click", () => {
        textEndpoint = btn.dataset.endpoint;
        document.querySelectorAll(".seg-btn[data-endpoint]").forEach((other) => {
          other.classList.toggle("is-active", other === btn);
        });
      });
    });

    $("textSwap").addEventListener("click", () => {
      const from = $("textLangFrom").value;
      $("textLangFrom").value = $("textLangTo").value;
      $("textLangTo").value = from;
    });

    $("textInput").addEventListener("input", () => {
      $("textCount").textContent = t("{0} caracteres", $("textInput").value.length);
    });

    $("textInput").addEventListener("keydown", (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        doTranslateText();
      }
    });

    $("translateBtn").addEventListener("click", doTranslateText);

    $("copyBtn").addEventListener("click", async () => {
      const text = $("textOutput").dataset.value || "";
      if (!text) return;
      try {
        await navigator.clipboard.writeText(text);
        showToast(t("Traducción copiada"), "success");
      } catch (err) {
        showToast(t("No se pudo copiar: {0}", err.message), "error");
      }
    });

    $("speakBtn").addEventListener("click", async () => {
      const text = $("textOutput").dataset.value || "";
      if (!text) return;
      const button = $("speakBtn");
      button.disabled = true;
      try {
        const res = await fetch("/api/tts", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            text,
            target_lang: normalizeLang($("textLangTo").value) || config.language_b,
            speaker_id: Number($("textSpeaker").value),
          }),
        });
        if (!res.ok) throw await responseError(res);
        const blob = await res.blob();
        playPreviewBlob(blob);
      } catch (err) {
        showToast(t("No se pudo sintetizar la voz: {0}", err.message), "error");
      } finally {
        button.disabled = false;
      }
    });
  }

  async function doTranslateText() {
    const text = $("textInput").value.trim();
    if (!text) {
      showToast(t("Escribe un texto para traducir."), "error");
      $("textInput").focus();
      return;
    }
    const source = normalizeLang($("textLangFrom").value);
    const target = normalizeLang($("textLangTo").value);
    if (!LANG_RE.test(source) || !LANG_RE.test(target)) {
      showToast(t("Revisa los códigos de idioma de origen y destino."), "error");
      return;
    }
    const button = $("translateBtn");
    setButtonBusy(button, true);
    const output = $("textOutput");
    const latency = $("translateLatency");
    latency.hidden = true;
    try {
      const res = await fetch("/api/translate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          source_lang: source,
          target_lang: target,
          endpoint: textEndpoint,
        }),
      });
      if (!res.ok) throw await responseError(res);
      const data = await res.json();
      output.textContent = data.translated_text;
      output.dataset.value = data.translated_text;
      output.classList.remove("is-empty");
      latency.textContent = `${data.latency_ms} ms · ${data.endpoint}`;
      latency.hidden = false;
      $("copyBtn").disabled = false;
      $("speakBtn").disabled = false;
    } catch (err) {
      output.textContent = t("No se pudo traducir: {0}", err.message);
      output.dataset.value = "";
      output.classList.add("is-empty");
      $("copyBtn").disabled = true;
      $("speakBtn").disabled = true;
      showToast(t("No se pudo traducir: {0}", err.message), "error");
    } finally {
      setButtonBusy(button, false);
    }
  }

  // --------------------------------------------------------------- archivos

  function bindVoice() {
    const input = $("audioFile");
    const dropzone = $("dropzone");

    const chooseFile = (file) => {
      if (!file) return;
      selectedFile = file;
      $("dropTitle").textContent = `${file.name} · ${(file.size / 1024).toFixed(1)} KiB`;
      $("filePreview").src = URL.createObjectURL(file);
      $("filePreview").hidden = false;
      $("asrBtn").disabled = false;
      $("s2stBtn").disabled = false;
      $("voiceResult").hidden = true;
      $("voiceResultAudio").hidden = true;
      $("voiceResultAudio").removeAttribute("src");
    };

    input.addEventListener("change", () => chooseFile(input.files && input.files[0]));

    ["dragenter", "dragover"].forEach((eventName) => {
      dropzone.addEventListener(eventName, (event) => {
        event.preventDefault();
        dropzone.classList.add("is-dragging");
      });
    });
    ["dragleave", "drop"].forEach((eventName) => {
      dropzone.addEventListener(eventName, (event) => {
        event.preventDefault();
        dropzone.classList.remove("is-dragging");
      });
    });
    dropzone.addEventListener("drop", (event) => {
      const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
      chooseFile(file);
    });

    $("asrBtn").addEventListener("click", async () => {
      if (!selectedFile) return;
      const language = normalizeLang($("voiceSource").value);
      if (!LANG_RE.test(language)) {
        showToast(t("Indica un código de idioma de origen válido."), "error");
        return;
      }
      const button = $("asrBtn");
      button.disabled = true;
      showVoiceResult(t("Transcribiendo…"), "", null);
      try {
        const params = new URLSearchParams({ language, filename: selectedFile.name });
        const res = await fetch(`/api/asr?${params}`, {
          method: "POST",
          headers: { "Content-Type": selectedFile.type || "application/octet-stream" },
          body: selectedFile,
        });
        if (!res.ok) throw await responseError(res);
        const data = await res.json();
        showVoiceResult(t("Transcripción · ASR ({0} ms)", data.latency_ms), data.text || t("(sin texto)"), null);
      } catch (err) {
        showVoiceResult(t("Error al transcribir"), err.message, null);
        showToast(t("No se pudo transcribir: {0}", err.message), "error");
      } finally {
        button.disabled = false;
      }
    });

    $("s2stBtn").addEventListener("click", async () => {
      if (!selectedFile) return;
      const source = normalizeLang($("voiceSource").value);
      const target = normalizeLang($("voiceTarget").value);
      const speaker = Number($("voiceSpeaker").value);
      if (!LANG_RE.test(source) || !LANG_RE.test(target)) {
        showToast(t("Revisa los idiomas de origen y destino."), "error");
        return;
      }
      const button = $("s2stBtn");
      button.disabled = true;
      showVoiceResult(t("Traduciendo voz…"), "", null);
      try {
        const params = new URLSearchParams({
          source_lang: source,
          target_lang: target,
          speaker_id: String(speaker),
          filename: selectedFile.name,
        });
        const res = await fetch(`/api/s2st?${params}`, {
          method: "POST",
          headers: { "Content-Type": selectedFile.type || "application/octet-stream" },
          body: selectedFile,
        });
        if (!res.ok) throw await responseError(res);
        const blob = await res.blob();
        const latency = res.headers.get("X-Latency-Ms");
        showVoiceResult(
          t("Voz traducida · S2ST {0}", latency ? `(${latency} ms)` : ""),
          `${source} → ${target} · voz ${speaker}`,
          blob
        );
      } catch (err) {
        showVoiceResult(t("Error al traducir voz"), err.message, null);
        showToast(t("No se pudo traducir la voz: {0}", err.message), "error");
      } finally {
        button.disabled = false;
      }
    });

    $("ttsBtn").addEventListener("click", async () => {
      const text = $("ttsText").value.trim();
      const language = normalizeLang($("ttsLang").value);
      const speaker = Number($("ttsSpeaker").value);
      const status = $("ttsStatus");
      if (!text) {
        showToast(t("Escribe un texto para sintetizar."), "error");
        return;
      }
      if (!LANG_RE.test(language)) {
        showToast(t("Indica un código de idioma válido."), "error");
        return;
      }
      const button = $("ttsBtn");
      button.disabled = true;
      status.textContent = t("Generando voz…");
      try {
        const res = await fetch("/api/tts", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text, target_lang: language, speaker_id: speaker }),
        });
        if (!res.ok) throw await responseError(res);
        const blob = await res.blob();
        const latency = res.headers.get("X-Latency-Ms") || "—";
        $("ttsAudio").hidden = false;
        playPreviewBlob(blob, $("ttsAudio"));
        status.textContent = t("Voz lista en {0} · voz {1} · {2} ms", language, speaker, latency);
      } catch (err) {
        status.textContent = t("Error: {0}", err.message);
        showToast(t("No se pudo generar la voz: {0}", err.message), "error");
      } finally {
        button.disabled = false;
      }
    });
  }

  function showVoiceResult(label, text, audioBlob) {
    $("voiceResult").hidden = false;
    $("voiceResultLabel").textContent = label;
    $("voiceResultText").textContent = text;
    const audio = $("voiceResultAudio");
    if (audioBlob) {
      audio.hidden = false;
      playPreviewBlob(audioBlob, audio);
    } else {
      audio.hidden = true;
      audio.removeAttribute("src");
    }
  }

  // ----------------------------------------------- interfaz igual al escritorio

  const TOOL_VIEWS = ["live", "text", "voice"];
  const STATE_LABELS = { idle: t("En espera"), listening: t("Escuchando"), capturing: t("Detectando voz"),
    processing: t("Traduciendo"), speaking: t("Reproduciendo") };
  const STATE_KINDS = { speaking: "ok", processing: "warn", capturing: "accent" };
  const TURN_STATUS = { processing: t("Procesando voz…"), subtitling: t("Generando subtítulos…"),
    cancelled: t("Cancelado por interrupción") };
  const SIDE_NAMES = { a: t("Tú"), b: t("Persona remota") };
  const DEFAULT_DEVICE = t("Predeterminado del sistema");

  let namesEs = {};
  let englishNames = {};
  let state = null;       // último /api/state
  let health = null;      // último /api/health
  let online = false;
  let settingsReady = false;
  let saveTimer = null;
  let saving = false;
  let saveAgain = false;
  let pending = false;    // arranque o parada del puente en curso
  let turnsSignature = "";
  let floatWindow = null;
  const settings = {};    // clave -> { get, set }

  const langName = (code) => namesEs[code] || englishNames[code] || code;
  const langLabel = (code) => `${langName(code)} (${code})`;

  async function api(path, options = {}) {
    const res = await fetch(path, { cache: "no-store", ...options });
    if (!res.ok) throw await responseError(res);
    return res.json();
  }

  function setText(id, text) {
    const node = $(id);
    if (node.textContent !== text) node.textContent = text;
  }

  function setError(node, message) {
    node.textContent = message;
    node.hidden = !message;
  }

  function setPill(node, text, kind) {
    node.textContent = text;
    node.className = node.className.replace(/status-\w+/, `status-${kind}`);
  }

  function formatLatency(ms) {
    if (typeof ms !== "number") return t("Sin respuestas todavía");
    return ms >= 1000 ? t("Última respuesta: {0} s", (ms / 1000).toFixed(1).replace(".", window.I18n.decimal))
      : t("Última respuesta: {0} ms", Math.round(ms));
  }

  function formatDuration(seconds) {
    const total = Math.max(0, Math.floor(seconds));
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    if (hours) return `${hours} h ${minutes} min`;
    return minutes ? `${minutes} min ${total % 60} s` : `${total} s`;
  }

  // -- vistas y menú ---------------------------------------------------------

  function setTab(name) {
    if (name !== "live") {
      if (convo.sessionRunning) stopSession();
      stopPreview();
      stopPlayback();
    }
    document.querySelectorAll(".view-switcher button").forEach((button) => {
      button.classList.toggle("is-active", button.dataset.view === name);
    });
    document.querySelectorAll(".view").forEach((view) => {
      view.hidden = view.id !== `view-${name}`;
    });
    if (name === "live") refreshDevices(false);
    if (TOOL_VIEWS.includes(name)) history.replaceState(null, "", `#${name}`);
    else history.replaceState(null, "", name === "call" ? location.pathname : `#${name}`);
    window.scrollTo(0, 0);
    document.querySelector("main").scrollTop = 0;
  }

  function bindShell() {
    const menu = $("mainMenu");
    const openMenu = (open) => {
      menu.hidden = !open;
      $("menuBtn").setAttribute("aria-expanded", String(open));
    };
    document.querySelectorAll("[data-view]").forEach((button) => {
      button.addEventListener("click", () => { openMenu(false); setTab(button.dataset.view); });
    });
    $("menuBtn").addEventListener("click", (event) => { event.stopPropagation(); openMenu(menu.hidden); });
    document.addEventListener("click", (event) => { if (!menu.contains(event.target)) openMenu(false); });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") openMenu(false);
      if ((event.ctrlKey || event.metaKey) && event.key === "q") quit();
    });
    $("aboutBtn").addEventListener("click", () => { openMenu(false); $("aboutDialog").showModal(); });
    $("quitBtn").addEventListener("click", () => { openMenu(false); quit(); });
    $("openAudioSettings").addEventListener("click", () => {
      $("setInputDevice").scrollIntoView({ block: "center", behavior: "smooth" });
      $("setInputDevice").focus();
    });
    for (const [id, key] of [["setInputDevice", "input_device"], ["setOutputDevice", "output_device"]]) {
      $(id).addEventListener("change", async () => {
        try { await persistConfig({ [key]: $(id).value }); } catch (err) { showToast(err.message); }
      });
    }
    $("refreshDevices").addEventListener("click", () => refreshDevices(true));
  }

  function quit() {
    closeFloat();
    window.close();
    showToast(t("Cierra esta pestaña para salir de la interfaz."));
  }

  // -- ventana flotante de subtítulos ----------------------------------------

  async function openFloat() {
    if (floatWindow && !floatWindow.closed) return;
    try {
      floatWindow = window.documentPictureInPicture
        ? await window.documentPictureInPicture.requestWindow({ width: 780, height: 190 })
        : window.open("", "seamless-subtitles", "width=780,height=190");
    } catch (_) {
      floatWindow = null;
    }
    if (!floatWindow) {
      showToast(t("El navegador bloqueó la ventana de subtítulos."));
      return;
    }
    const doc = floatWindow.document;
    doc.title = t("Subtítulos — Seamless Driver");
    const style = doc.createElement("link");
    style.rel = "stylesheet";
    style.href = `${location.origin}/static/styles.css`;
    doc.head.replaceChildren(style);
    const part = (tag, className, id) => {
      const node = doc.createElement(tag);
      node.className = className;
      if (id) node.id = id;
      return node;
    };
    const surface = part("div", "floating-surface", "floatSurface");
    const head = part("div", "float-head");
    head.append(part("span", "float-dot"), part("span", "float-meta", "floatMeta"), part("span", "float-state", "floatState"));
    const lines = part("div", "float-lines");
    lines.append(part("div", "float-previous", "floatPrevious"), part("div", "float-translation", "floatTranslation"));
    surface.append(head, lines, part("div", "float-source", "floatSource"));
    doc.body.className = "floating";
    doc.body.replaceChildren(surface);
    renderSubtitles();
  }

  function closeFloat() {
    if (floatWindow && !floatWindow.closed) floatWindow.close();
    floatWindow = null;
  }

  // -- puente ------------------------------------------------------------------

  async function toggleBridge() {
    const running = Boolean(state && state.bridge.running);
    // La ventana solo puede abrirse dentro del clic del usuario.
    if (!running && $("floatSwitch").checked && config.subtitles) openFloat();
    pending = true;
    renderBridgeButton(running);
    try {
      state = await api(`/api/bridge/${running ? "stop" : "start"}`, { method: "POST" });
      showToast(running ? t("Puente detenido") : t("Puente iniciado"));
    } catch (err) {
      closeFloat();
      showToast(t(running ? "No se pudo detener el puente: {0}" : "No se pudo iniciar el puente: {0}", err.message));
    }
    pending = false;
    render();
  }

  function renderBridgeButton(running) {
    const button = $("bridgeBtn");
    const label = pending ? (running ? t("Deteniendo…") : t("Iniciando…"))
      : (running ? t("Detener puente") : t("Iniciar puente"));
    if (button.textContent !== label) {
      button.textContent = label;
      window.I18n.decorate(button.parentElement);
    }
    button.disabled = pending || !online;
    button.classList.toggle("destructive", running);
    button.classList.toggle("suggested", !running);
  }

  function renderStatusPill() {
    const pill = $("headerPill");
    if (!online) return setPill(pill, t("Servicio sin conexión"), "error");
    if (state.bridge.running) return setPill(pill, t("Puente activo"), "ok");
    if (!state.virtual.ready) return setPill(pill, t("Dispositivos pendientes"), "warn");
    const local = config.pipeline === "local" && state.local.available
      && [config.language_a, config.language_b].every((code) => ["spa", "es", "eng", "en"].includes(code));
    if (!local && health && !health.ok) return setPill(pill, t("API sin conexión"), "warn");
    return setPill(pill, t("Listo"), "ok");
  }

  function renderHealth() {
    const label = $("sysHealth");
    if (!health) {
      setText("heroApi", t("Servidores de voz: comprobando…"));
      label.textContent = t("Comprobando conexión…");
      return;
    }
    if (health.ok) {
      const data = health.health || {};
      let details = data.model_name ? ` · ${data.model_name} v${data.version || "?"}` : "";
      if (data.model_loaded === false) details += t(" · modelo sin cargar");
      setText("heroApi", t("Servidores de voz: conectados{0}", details));
    } else {
      setText("heroApi", t("Servidores de voz: hay endpoints sin conexión"));
    }
    label.classList.toggle("error-text", !health.ok);
    const lines = (health.endpoints || []).map((item) =>
      `${t(item.name)}: ${item.ok ? t("conectado") : item.error || t("sin respuesta")} · ${item.url}`);
    setText("sysHealth", lines.join("\n") || t("Sin conexión: {0}", health.error || "sin respuesta"));
  }

  async function checkHealth() {
    try { health = await api("/api/health"); } catch (err) { health = { ok: false, error: err.message }; }
    renderHealth();
    if (online) renderStatusPill();
  }

  function deviceDescription(list, name) {
    if (!name) return t("predeterminado del sistema");
    const item = list.find((device) => device.name === name);
    return item ? item.description : t("{0} (no disponible)", name);
  }

  function turnCard(turn) {
    const card = makeEl("div", "turn-card");
    const head = makeEl("div", "row");
    const side = turn.side || "a";
    head.appendChild(makeEl("span", `side-badge side-${side}-badge`, SIDE_NAMES[side]));
    head.appendChild(makeEl("span", "muted", `${langName(turn.source_lang)} → ${langName(turn.target_lang)}`));
    if (turn.ts) {
      head.appendChild(makeEl("span", "muted push", new Date(turn.ts * 1000).toLocaleTimeString(window.I18n.lang, { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })));
    }
    card.appendChild(head);
    const line = (className, text) => card.appendChild(makeEl("div", className, text));
    const translated = (turn.translated_text || "").trim();
    const source = (turn.source_text || "").trim();
    if (["processing", "subtitling", "cancelled"].includes(turn.status) && !translated) line("muted", TURN_STATUS[turn.status]);
    else if (translated) line("turn-translation", translated);
    else if (turn.error) line("error-text", t("Error: {0}", turn.error));
    else if (turn.status === "done") {
      line("muted", config.subtitles ? t("Turno completado.") : t("Voz traducida reproducida en el otro lado."));
    }
    if (source) line("turn-source muted", `«${source}»`);
    if (turn.error && translated) line("error-text", t("Error: {0}", turn.error));
    if (typeof turn.first_audio_queued_ms === "number") {
      line("muted", t("Primer audio encolado: {0} s desde el cierre del fragmento.", (turn.first_audio_queued_ms / 1000).toFixed(2)));
    }
    if (turn.warnings && turn.warnings.length) line("muted", t("Avisos: {0}", turn.warnings.join("; ")));
    return card;
  }

  function renderTurns(turns) {
    const signature = JSON.stringify([config.subtitles, turns.slice(-12)]);
    if (signature === turnsSignature) return;
    turnsSignature = signature;
    const box = $("callTurns");
    if (!turns.length) {
      box.replaceChildren(makeEl("div", "muted",
        t("Aún no hay turnos. Inicia el puente y habla con naturalidad; cada intervención aparecerá aquí.")));
      return;
    }
    box.replaceChildren(...turns.slice(-8).reverse().map(turnCard));
  }

  // Recorta por el principio: en un subtítulo interesa lo último.
  function clipTail(text, limit) {
    if (text.length <= limit) return text;
    const tail = text.slice(-limit);
    return `… ${tail.slice(tail.indexOf(" ") + 1)}`;
  }

  // Une los fragmentos seguidos de la misma persona (igual que caption_groups en Python).
  function captionGroups(turns) {
    const groups = [];
    for (const turn of turns) {
      if (turn.status === "cancelled" && !turn.translated_text) continue;
      const last = groups.length ? groups[groups.length - 1].at(-1) : null;
      if (last && last.side === turn.side && (turn.ts || 0) - (last.ts || 0) <= 10) groups.at(-1).push(turn);
      else groups.push([turn]);
    }
    return groups;
  }

  const captionText = (group, key, limit) =>
    clipTail(group.map((turn) => (turn[key] || "").trim()).filter(Boolean).join(" "), limit);

  function renderSubtitles() {
    const turns = state ? state.bridge.turns : [];
    const enabled = Boolean(state && state.bridge.running && config.subtitles);
    const groups = captionGroups(turns);
    const group = groups.at(-1);
    let side = "";
    let meta = t("Subtítulos en vivo");
    let translation = enabled ? t("Aún no hay voz traducida.") : t("Subtítulos desactivados en Ajustes.");
    let source = enabled ? t("Cuando alguno de los dos hable, verás aquí la traducción.")
      : t("Activa «Generar subtítulos» para ver el texto de la conversación.");
    let previous = "";
    if (group) {
      const last = group.at(-1);
      side = last.side;
      meta = `${SIDE_NAMES[last.side]} · ${langName(last.source_lang)} → ${langName(last.target_lang)}`;
      translation = last.error ? t("Error: {0}", last.error)
        : captionText(group, "translated_text", 260) || TURN_STATUS[last.status] || t("Esperando voz…");
      source = captionText(group, "source_text", 130);
      if (groups.length > 1) previous = captionText(groups.at(-2), "translated_text", 110);
      if (!enabled) translation = t("Subtítulos desactivados en Ajustes.");
    }
    setText("bigMeta", meta);
    setText("bigTranslation", translation);
    setText("bigSource", source);
    if (floatWindow && !floatWindow.closed) {
      const sides = state ? state.bridge.sides : {};
      const busy = ["capturing", "processing", "speaking"].map((name) =>
        Object.values(sides).find((info) => info.state === name) && STATE_LABELS[name]).filter(Boolean);
      for (const [id, text] of [["floatMeta", meta], ["floatState", busy[0] || ""], ["floatPrevious", previous],
        ["floatTranslation", translation], ["floatSource", source]]) {
        const node = floatWindow.document.getElementById(id);
        if (node && node.textContent !== text) node.textContent = text;
      }
      const surface = floatWindow.document.getElementById("floatSurface");
      if (surface) surface.dataset.side = side;
    }
  }

  function render() {
    if (!online) return renderOffline();
    const { bridge, virtual, devices, daemon, local } = state;
    const running = Boolean(bridge.running);
    setText("heroTitle", running ? t("Llamada en curso") : t("Puente detenido"));
    setText("heroDesc", running
      ? t("El puente está traduciendo en ambos sentidos. Usa los dispositivos virtuales en tu app de llamadas; puedes minimizar esta ventana.")
      : t("Inicia el puente para traducir tu voz y la de la persona remota."));
    setError($("heroError"), bridge.error || "");
    renderBridgeButton(running);

    for (const side of ["a", "b"]) {
      const panel = $(`side-${side}`);
      const part = (key) => panel.querySelector(`[data-k="${key}"]`);
      const info = bridge.sides[side] || {};
      const sideState = running ? info.state || "idle" : "idle";
      setPill(part("state"), STATE_LABELS[sideState], STATE_KINDS[sideState] || "idle");
      const [from, to] = side === "a" ? [config.language_a, config.language_b] : [config.language_b, config.language_a];
      part("lang").textContent = `${langLabel(from)} → ${langLabel(to)}`;
      part("level").style.width = `${running ? Math.min(1, bridge.levels[side] || 0) * 100 : 0}%`;
      part("latency").textContent = formatLatency(info.latency_ms);
      setError(part("error"), info.error || "");
    }
    setText("physicalSummary", t("Dispositivos físicos: micrófono {0} · salida {1}.", deviceDescription(devices.microphones, config.physical_mic), deviceDescription(devices.outputs, config.physical_output)));
    $("clearTurns").disabled = !bridge.turns.length;
    renderTurns(bridge.turns);
    renderSubtitles();
    if (!running && !pending) closeFloat();

    setText("appMic", virtual.call_app_mic || "Seamless Driver Mic");
    setText("appSpeaker", virtual.call_app_speaker || "Seamless Driver Call");
    if (virtual.call_app_mic) {  // Windows y macOS
      setText("virtualTitle", t("Dispositivos virtuales"));
      setText("virtualNote", t("Son cables de audio instalados en el sistema; la app no puede crearlos."));
      $("virtualNames").hidden = true;
    }
    setText("sysService", t("Servicio local activo · versión {0} · PID {1} · puerto {2} · en marcha desde hace {3}.", daemon.version, daemon.pid, daemon.port, formatDuration(Date.now() / 1000 - daemon.started_at)));
    setError($("sysServiceError"), "");
    setText("virtualCall", t("Seamless Driver Call: {0}", virtual.call_sink ? "disponible" : "no disponible"));
    setText("virtualMic", t("Seamless Driver Mic: {0}", virtual.mic_sink && virtual.mic_source ? "disponible" : "no disponible"));
    setError($("virtualError"), virtual.error || "");
    $("sysLocal").classList.toggle("error-text", !local.available);
    setText("sysLocal", local.available
      ? t("Disponible sin conexión: Whisper base + Opus-MT es↔en + Piper (español ↔ inglés).")
      : t("No disponible ({0}). Repite la instalación para repararlo.", local.message || "no instalado"));
    const list = (items, empty) => items.map((item) => `• ${item.description} (${item.name})`).join("\n") || empty;
    setText("sysMics", list(devices.microphones, t("No se detectaron micrófonos físicos.")));
    setText("sysOutputs", list(devices.outputs, t("No se detectaron salidas de audio.")));
    $("checkHealth").disabled = $("refreshSystem").disabled = false;
    fillDevices("physical_mic", devices.microphones);
    fillDevices("physical_output", devices.outputs);
    renderStatusPill();
  }

  function renderOffline() {
    renderStatusPill();
    setText("heroTitle", t("Servicio no disponible"));
    setText("heroDesc", t("Iniciando o reconectando con el servicio local de Seamless Driver…"));
    setText("heroApi", t("Servidores de voz: sin comprobar"));
    renderBridgeButton(false);
    for (const side of ["a", "b"]) {
      setPill($(`side-${side}`).querySelector('[data-k="state"]'), t("Sin conexión"), "error");
    }
    setText("sysService", t("No se puede conectar con el servicio local. Se reintentará automáticamente."));
    $("checkHealth").disabled = $("refreshSystem").disabled = true;
    closeFloat();
  }

  async function poll() {
    try {
      const next = await api("/api/state");
      if (!pending) state = next;
      online = true;
      if (!settingsReady && state) {
        config = { ...FALLBACK_CONFIG, ...state.config };
        applyConfigToUI();
        settingsReady = true;
      }
    } catch (_) {
      online = false;
    }
    render();
    setTimeout(poll, 500);
  }

  // -- ajustes -----------------------------------------------------------------

  function scheduleSave(delay = 450) {
    clearTimeout(saveTimer);
    setText("saveStatus", t("Guardando…"));
    $("saveStatus").classList.remove("error-text");
    saveTimer = setTimeout(save, delay);
  }

  async function save() {
    if (saving) { saveAgain = true; return; }
    saving = true;
    const patch = {};
    const endpoints = {};
    for (const [key, field] of Object.entries(settings)) {
      if (!field.valid()) continue;
      const [group, op, name] = key.split(".");
      if (group === "endpoints") (endpoints[op] = endpoints[op] || {})[name] = field.get();
      else patch[key] = field.get();
    }
    patch.endpoints = endpoints;
    try {
      const data = await api("/api/config", { method: "PUT", body: JSON.stringify(patch),
        headers: { "Content-Type": "application/json" } });
      config = { ...FALLBACK_CONFIG, ...data.config };
      if (window.I18n.resolve(config.ui_language) !== window.I18n.lang) return location.reload();
      applyToolInputs();
      const invalid = Object.values(settings).some((field) => !field.valid());
      setText("saveStatus", invalid ? t("Hay una URL no válida sin guardar") : t("Guardado"));
      $("saveStatus").classList.toggle("error-text", invalid);
      renderEndpointSummaries();
      checkHealth();
    } catch (err) {
      setText("saveStatus", t("Error al guardar"));
      $("saveStatus").classList.add("error-text");
      showToast(t("No se pudieron guardar los ajustes: {0}", err.message));
    }
    saving = false;
    if (saveAgain) { saveAgain = false; scheduleSave(60); }
  }

  function sym(id) {
    const node = svgIcon(id);
    node.setAttribute("class", "sym");
    return node;
  }

  function button(label, onClick, className = "btn") {
    const node = makeEl("button", className, label);
    node.type = "button";
    node.addEventListener("click", () => onClick(node));
    return node;
  }

  function group(title, description, ...rows) {
    const box = makeEl("section", "pref-group");
    box.appendChild(makeEl("h3", "", title));
    box.appendChild(makeEl("p", "muted", description));
    const list = makeEl("div", "boxed-list");
    list.append(...rows);
    box.appendChild(list);
    $("settingsForm").appendChild(box);
    return list;
  }

  function rowText(title, subtitle) {
    const text = makeEl("span", "row-text");
    text.appendChild(makeEl("span", "", title));
    if (subtitle) text.appendChild(makeEl("small", "", subtitle));
    return text;
  }

  function entryRow(key, title, { type = "text", check = () => true } = {}) {
    const row = makeEl("label", "row-item entry-row");
    const box = makeEl("span", "row-text");
    box.appendChild(makeEl("small", "", title));
    const input = makeEl("input");
    input.type = type;
    input.spellcheck = false;
    input.autocomplete = type === "password" ? "new-password" : "off";
    input.id = `cfg-${key}`;
    box.appendChild(input);
    row.appendChild(box);
    if (type === "password") {
      const reveal = button("", (node) => {
        input.type = input.type === "password" ? "text" : "password";
        node.replaceChildren(sym(input.type === "password" ? "a-view-reveal" : "a-view-conceal"));
      }, "icon-flat");
      reveal.title = t("Mostrar u ocultar");
      reveal.appendChild(sym("a-view-reveal"));
      row.append(sym("a-document-edit"), reveal);
    }
    const valid = () => check(input.value.trim());
    input.addEventListener("input", () => {
      row.classList.toggle("invalid", !valid());
      renderEndpointSummaries();
      scheduleSave();
    });
    settings[key] = { get: () => input.value.trim(), set: (value) => { input.value = value ?? ""; }, valid };
    return row;
  }

  function spinRow(key, title, subtitle, low, high, step, digits = 0) {
    const row = makeEl("div", "row-item");
    row.appendChild(rowText(title, subtitle));
    const input = makeEl("input", "spin-value");
    input.inputMode = "decimal";
    input.id = `cfg-${key}`;
    input.setAttribute("aria-label", title);
    let value = low;
    const show = () => { input.value = value.toFixed(digits).replace(".", window.I18n.decimal); };
    const change = (next) => {
      if (Number.isFinite(next)) value = Number(Math.min(high, Math.max(low, next)).toFixed(digits));
      show();
      scheduleSave();
    };
    input.addEventListener("change", () => change(Number(input.value.replace(",", "."))));
    row.appendChild(input);
    for (const [icon, delta, label] of [["a-list-remove", -step, t("Menos")], ["a-list-add", step, t("Más")]]) {
      const node = button("", () => change(value + delta), "round");
      node.setAttribute("aria-label", `${label}: ${title}`);
      node.appendChild(sym(icon));
      row.appendChild(node);
    }
    settings[key] = { get: () => value, set: (next) => { value = Number(next); show(); }, valid: () => true };
    return row;
  }

  function comboRow(key, title, subtitle, options) {
    const row = makeEl("label", "row-item");
    row.appendChild(rowText(title, subtitle));
    const box = makeEl("auto-combo", "combo");
    const select = makeEl("select");
    select.setAttribute("aria-label", title);
    select.id = `cfg-${key}`;
    const fill = (items, current) => {
      select.replaceChildren(...items.map(([value, text]) => new Option(text, value)));
      select.value = current;
      if (select.selectedIndex < 0) select.selectedIndex = 0;
    };
    fill(options, options.length ? options[0][0] : "");
    select.addEventListener("change", () => { renderEndpointSummaries(); scheduleSave(); });
    box.appendChild(select);
    row.appendChild(box);
    settings[key] = {
      get: () => select.value,
      set: (value) => {
        if (value && !Array.from(select.options).some((o) => o.value === value)) {
          select.add(new Option(t("{0} (no disponible)", value), value));
        }
        select.value = value || "";
      },
      valid: () => true,
      fill,
    };
    return row;
  }

  function fillDevices(key, devices) {
    const field = settings[key];
    if (!field) return;
    const signature = JSON.stringify(devices);
    if (field.signature === signature) return;
    field.signature = signature;
    const current = config[key] || "";
    const items = [["", DEFAULT_DEVICE], ...devices.map((d) => [d.name, d.description])];
    if (current && !devices.some((d) => d.name === current)) items.push([current, t("{0} (no disponible)", current)]);
    field.fill(items, current);
  }

  function switchRow(key, title, subtitle) {
    const row = makeEl("label", "row-item");
    row.appendChild(rowText(title, subtitle));
    const input = makeEl("input", "switch");
    input.type = "checkbox";
    input.id = `cfg-${key}`;
    input.addEventListener("change", () => scheduleSave());
    row.appendChild(input);
    settings[key] = { get: () => input.checked, set: (value) => { input.checked = Boolean(value); }, valid: () => true };
    return row;
  }

  function voiceRow() {
    const row = makeEl("div", "row-item");
    row.appendChild(rowText(t("Grabación de referencia"), t("WAV PCM 16 bits mono, entre 3 y 60 segundos.")));
    const label = makeEl("span", "muted", t("Sin archivo"));
    const file = makeEl("input");
    file.type = "file";
    file.accept = ".wav,audio/wav";
    file.hidden = true;
    let path = "";
    const set = (value) => { path = value || ""; label.textContent = path ? path.split(/[\\/]/).pop() : t("Sin archivo"); };
    file.addEventListener("change", async () => {
      if (!file.files.length) return;
      try {
        set((await api("/api/voice-reference", { method: "POST", body: file.files[0] })).path);
        scheduleSave();
      } catch (err) {
        showToast(err.message);
      }
      file.value = "";
    });
    row.append(label, button(t("Elegir WAV…"), () => file.click()), file);
    settings.voice_reference = { get: () => path, set, valid: () => true };
    return row;
  }

  const validUrl = (value) => !value || /^https?:\/\/[^\s/]+\S*$/.test(value) || /^\/(?!\/)\S*$/.test(value);

  function expanderRow(op, spec) {
    const box = makeEl("div", "expander");
    const head = button("", () => {
      const open = body.hidden;
      body.hidden = !open;
      head.setAttribute("aria-expanded", String(open));
      const next = sym(open ? "a-pan-up" : "a-pan-down");
      chevron.replaceWith(next);
      chevron = next;
    }, "row-item expander-head");
    head.setAttribute("aria-expanded", "false");
    head.appendChild(rowText(t(spec.name), " "));
    let chevron = sym("a-pan-down");
    head.appendChild(chevron);
    const body = makeEl("div", "expander-body");
    body.hidden = true;
    const key = (name) => `endpoints.${op}.${name}`;
    body.append(
      entryRow(key("url"), t("URL o ruta"), { check: validUrl }),
      comboRow(key("format"), t("Formato de la petición"), "", Object.entries(spec.formats).map(([value, label]) => [value, t(label)])),
      entryRow(key("model"), t("Modelo (vacío = el habitual del formato)")),
      entryRow(key("api_key"), t("Clave de API de este endpoint (opcional)"), { type: "password" }),
    );
    if (op === "tts") body.appendChild(entryRow(key("voice"), t("Voz (solo formatos Gufo y OpenAI)")));
    box.append(head, body);
    return box;
  }

  function renderEndpointSummaries() {
    if (!endpointSpec || !settings.base_url) return;
    const base = (settings.base_url.get() || config.base_url).replace(/\/$/, "");
    for (const [op, spec] of Object.entries(endpointSpec.functions)) {
      const format = settings[`endpoints.${op}.format`].get();
      const path = spec.paths[format];
      let url = settings[`endpoints.${op}.url`].get();
      if (!url) url = base + path;
      else if (url.startsWith("/")) url = base + url;
      else {
        try {
          const parsed = new URL(url);
          const own = parsed.pathname.replace(/\/$/, "");
          if (!own) url = parsed.origin + path;
          else if (own.endsWith("/v1")) url = parsed.origin + own + path.slice(3);
        } catch (_) { /* a medio escribir */ }
      }
      document.querySelector(`[data-op="${op}"] small`).textContent = `${url} · ${t(spec.formats[format])}`;
    }
  }

  function applyEndpoints(endpoints) {
    for (const [op, entry] of Object.entries(endpoints || {})) {
      for (const [name, value] of Object.entries(entry)) {
        const field = settings[`endpoints.${op}.${name}`];
        if (field) field.set(value);
      }
    }
    renderEndpointSummaries();
  }

  function buildSettings() {
    group(t("Servidor principal"), t("Se usa en todas las funciones que no tengan un endpoint propio más abajo."),
      entryRow("base_url", t("URL base"), { check: (value) => /^https?:\/\/[^\s/]+\S*$/.test(value) }),
      entryRow("api_key", t("Clave de API (opcional)"), { type: "password" }),
      spinRow("timeout_s", t("Tiempo de espera"), t("Segundos máximos por petición a la API."), 5, 600, 5));

    const preset = makeEl("div", "row-item");
    preset.appendChild(rowText(t("Rellenar automáticamente"), t("Detecta lo que sirve Gufo (también con strix-serve) o vuelve al servidor principal.")));
    preset.appendChild(button(t("Restablecer"), () => { applyEndpoints(endpointSpec.presets.seamless); scheduleSave(); }));
    preset.appendChild(button(t("Detectar Gufo"), async (node) => {
      node.disabled = true;
      try {
        const data = await api("/api/endpoints/gufo");
        if (data.detected.length) { applyEndpoints(data.endpoints); scheduleSave(); }
        showToast(data.message);
      } catch (err) {
        showToast(t("No se pudo buscar Gufo: {0}", err.message));
      }
      node.disabled = false;
    }));
    const expanders = Object.entries(endpointSpec ? endpointSpec.functions : {}).map(([op, spec]) => {
      const box = expanderRow(op, spec);
      box.dataset.op = op;
      return box;
    });
    group(t("Endpoints por función"), t("Elige el servidor y el formato de cada función. La URL puede ser completa, solo el servidor, o una ruta como /v1/translate; vacía usa el servidor principal."),
      preset, ...expanders);

    const languages = Object.keys(englishNames)
      .sort((a, b) => langName(a).localeCompare(langName(b), window.I18n.lang))
      .map((code) => [code, langLabel(code)]);
    group(t("Idiomas y voces"), t("El lado A eres tú y el lado B es la persona remota. Las voces van de 0 a 199."),
      comboRow("language_a", t("Idioma del lado A (tú)"), "", languages),
      comboRow("language_b", t("Idioma del lado B (persona remota)"), "", languages),
      spinRow("speaker_a", t("Voz del lado A"), t("Voz de SeamlessM4T; Piper usa una voz fija por idioma."), 0, 199, 1),
      spinRow("speaker_b", t("Voz del lado B"), t("Voz de SeamlessM4T; Piper usa una voz fija por idioma."), 0, 199, 1),
      comboRow("pipeline", t("Ruta de traducción"), "", [["local", t("Rápido local · Whisper + Opus-MT + Piper")],
        ["s2st", t("SeamlessM4T S2ST directo")], ["cascade", t("SeamlessM4T en cascada")]]));

    group(t("Puente de audio y detección de voz"), t("Los cambios de dispositivos y VAD se aplican al reiniciar el puente."),
      switchRow("streaming", t("Traducción por fragmentos"), t("Procesar mientras continúa la conversación. Compatible con local y SeamlessM4T.")),
      spinRow("stream_chunk_ms", t("Duración máxima del fragmento"), t("Milisegundos. Fragmentos cortos responden antes, pero pierden contexto."), 1500, 10000, 500),
      spinRow("stream_silence_ms", t("Pausa entre fragmentos"), t("Milisegundos de silencio para enviar antes del máximo."), 200, 1000, 50),
      switchRow("voice_clone", t("Usar mi voz al traducir hacia la llamada"), t("XTTS v2 con una grabación de referencia. Se aplica solo a lo que escucha la persona remota; si falla, se usa la voz normal.")),
      voiceRow(),
      comboRow("overlap", t("Si habláis a la vez"), t("Qué hacer con la traducción del interlocutor."), [["wait", t("Esperar a que termines")],
        ["mix", t("Sonar a la vez")], ["interrupt", t("Interrumpirla (se pierde)")]]),
      comboRow("physical_mic", t("Micrófono físico"), "", [["", DEFAULT_DEVICE]]),
      comboRow("physical_output", t("Auriculares o altavoz de salida"), "", [["", DEFAULT_DEVICE]]),
      spinRow("vad_threshold", t("Umbral VAD del micrófono"), t("RMS mínimo para detectar tu voz (0,001–0,5)."), 0.001, 0.5, 0.002, 3),
      spinRow("remote_vad_threshold", t("Umbral VAD de la llamada"), t("RMS mínimo para detectar la voz remota (0,001–0,5)."), 0.001, 0.5, 0.002, 3),
      spinRow("silence_ms", t("Silencio para cerrar frase"), t("Milisegundos de silencio antes de enviar el turno."), 200, 5000, 50),
      spinRow("min_utterance_ms", t("Duración mínima de voz"), t("Milisegundos mínimos para considerar una frase."), 100, 3000, 50),
      spinRow("max_utterance_ms", t("Duración máxima por turno"), t("Corta frases muy largas y las envía a traducir."), 1000, 30000, 500),
      switchRow("fallback", t("Respaldo con SeamlessM4T"), t("Si la ruta rápida local falla o el idioma no es español ↔ inglés, usar SeamlessM4T (S2ST y, si falla, cascada).")),
      switchRow("subtitles", t("Generar subtítulos"), t("Transcribir y traducir el texto tras cada turno.")),
      switchRow("auto_turn", t("Turnos automáticos"), t("Alternar el turno activo tras cada respuesta.")));

    group(t("Interfaz"), t("Idioma de los menús y textos."),
      comboRow("ui_language", t("Idioma de la interfaz"), "",
        [["auto", t("Automático (sistema)")], ["es", "Español"], ["en", "English"]]));

    const status = makeEl("div", "row-item");
    status.appendChild(rowText(t("Estado")));
    const saved = makeEl("span", "muted", t("Listo"));
    saved.id = "saveStatus";
    status.appendChild(saved);
    group(t("Guardado"), t("Los ajustes se guardan automáticamente en ~/.config/seamless-driver/config.json."), status);
  }

  // Campos de las herramientas (conversación, texto y archivos).
  function applyToolInputs() {
    const cfg = config;
    $("langA").value = cfg.language_a;
    $("langB").value = cfg.language_b;
    $("autoTurnToggle").checked = Boolean(cfg.auto_turn);
    $("textLangFrom").value = cfg.language_a;
    $("textLangTo").value = cfg.language_b;
    $("textSpeaker").value = cfg.speaker_b;
    $("voiceSource").value = cfg.language_a;
    $("voiceTarget").value = cfg.language_b;
    $("voiceSpeaker").value = cfg.speaker_b;
    $("ttsLang").value = cfg.language_b;
    $("ttsSpeaker").value = cfg.speaker_b;
    setSelectValue("setInputDevice", cfg.input_device || "");
    setSelectValue("setOutputDevice", cfg.output_device || "");
    $("statPipeline").textContent = pipelineTag(cfg.pipeline);
    $("routeEndpoint").textContent = cfg.base_url;
    updateLanguageLabels();
    updateModeUI();
    if (!convo.sessionRunning) {
      updateSessionUI();
      updateRouteUI();
    }
  }

  // Se llama al leer la configuración y cuando la cambian las herramientas.
  function applyConfigToUI() {
    for (const [key, field] of Object.entries(settings)) {
      if (!key.startsWith("endpoints.") && key in config) field.set(config[key]);
    }
    applyEndpoints(config.endpoints);
    if (state) {
      for (const key of ["physical_mic", "physical_output"]) if (settings[key]) settings[key].signature = "";
    }
    applyToolInputs();
  }

  // ------------------------------------------------------------------- init

  function populateLanguages() {
    const items = Object.keys(englishNames)
      .sort((a, b) => langName(a).localeCompare(langName(b), window.I18n.lang));
    for (const id of ["langA", "langB", "textLangFrom", "textLangTo", "voiceSource", "voiceTarget", "ttsLang"]) {
      $(id).replaceChildren(...items.map((code) => new Option(langLabel(code), code)));
    }
  }

  async function init() {
    bindShell();
    bindDeck();
    bindDeckOptions();
    bindText();
    bindVoice();
    $("textOutput").classList.add("is-empty");
    $("bridgeBtn").addEventListener("click", toggleBridge);
    $("clearTurns").addEventListener("click", async () => {
      try { await api("/api/turns/clear", { method: "POST" }); showToast(t("Historial borrado")); }
      catch (err) { showToast(t("No se pudo limpiar el historial: {0}", err.message)); }
    });
    $("checkHealth").addEventListener("click", () => { health = null; renderHealth(); checkHealth(); });
    $("refreshSystem").addEventListener("click", async () => {
      try { await api("/api/devices/refresh", { method: "POST" }); showToast(t("Dispositivos actualizados")); }
      catch (err) { showToast(t("No se pudieron actualizar los dispositivos: {0}", err.message)); }
    });
    $("floatSwitch").addEventListener("change", () => {
      if (!$("floatSwitch").checked) closeFloat();
      else if (state && state.bridge.running) openFloat();
    });
    try {
      const data = await api("/api/languages");
      englishNames = data.languages;
      namesEs = window.I18n.lang === "es" ? data.names_es : {};
      populateLanguages();
      endpointSpec = await api("/api/endpoints");
    } catch (err) {
      showToast(t("No se pudo cargar la interfaz: {0}", err.message));
    }
    buildSettings();
    window.I18n.apply(document.body);
    await loadConfig();
    const start = location.hash.slice(1);
    if (document.getElementById(`view-${start}`)) setTab(start);
    poll();
    checkHealth();
    setInterval(checkHealth, 12000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
