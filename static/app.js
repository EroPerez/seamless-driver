(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const LANGUAGES = [
    ["spa", "Español"], ["eng", "Inglés"], ["fra", "Francés"], ["deu", "Alemán"],
    ["ita", "Italiano"], ["por", "Portugués"], ["cat", "Catalán"], ["glg", "Gallego"],
    ["eus", "Vasco"], ["nld", "Neerlandés"], ["swe", "Sueco"], ["nor", "Noruego"],
    ["dan", "Danés"], ["fin", "Finés"], ["isl", "Islandés"], ["pol", "Polaco"],
    ["ces", "Checo"], ["slk", "Eslovaco"], ["hun", "Húngaro"], ["ron", "Rumano"],
    ["bul", "Búlgaro"], ["hrv", "Croata"], ["srp", "Serbio"], ["slv", "Esloveno"],
    ["lit", "Lituano"], ["lvs", "Letón"], ["est", "Estonio"], ["ell", "Griego"],
    ["rus", "Ruso"], ["ukr", "Ucraniano"], ["bel", "Bielorruso"], ["tur", "Turco"],
    ["ara", "Árabe"], ["arb", "Árabe (MSA)"], ["heb", "Hebreo"], ["pes", "Persa"],
    ["hin", "Hindi"], ["urd", "Urdu"], ["ben", "Bengalí"], ["tam", "Tamil"],
    ["tel", "Telugu"], ["mar", "Maratí"], ["guj", "Guyaratí"], ["kan", "Canarés"],
    ["mal", "Malabar"], ["cmn", "Chino mandarín"], ["jpn", "Japonés"], ["kor", "Coreano"],
    ["vie", "Vietnamita"], ["tha", "Tailandés"], ["ind", "Indonesio"], ["tgl", "Filipino"],
    ["mya", "Birmano"], ["khm", "Jemer"], ["swh", "Suajili"], ["afr", "Afrikáans"],
    ["amh", "Amárico"], ["hau", "Hausa"], ["ibo", "Igbo"], ["yor", "Yoruba"],
    ["zul", "Zulú"], ["xho", "Xhosa"], ["som", "Somalí"], ["oci", "Occitano"],
  ];
  const LANGUAGE_NAMES = Object.fromEntries(LANGUAGES);
  const LANG_RE = /^[a-zA-Z][a-zA-Z0-9_-]{1,11}$/;

  function pipelineTag(value) {
    if (value === "local") return "Local";
    if (value === "cascade") return "Cascada";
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
    return LANGUAGE_NAMES[key] || key.toUpperCase() || "—";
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

  // --------------------------------------------------------------- pestañas

  function setTab(name) {
    if (name !== "live" && convo.sessionRunning) stopSession();
    if (name !== "live") {
      stopPreview();
      stopPlayback();
    }
    document.querySelectorAll(".tab").forEach((tab) => {
      const active = tab.dataset.tab === name;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll(".panel").forEach((panel) => {
      const active = panel.id === `panel-${name}`;
      panel.classList.toggle("is-active", active);
      panel.hidden = !active;
    });
    if (name === "settings") refreshDevices(false);
  }

  function bindTabs() {
    document.querySelectorAll(".tab").forEach((tab) => {
      tab.addEventListener("click", () => setTab(tab.dataset.tab));
    });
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
      showToast(`No se pudo leer la configuración: ${err.message}`, "error");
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

  async function loadEndpointSpec() {
    const res = await fetch("/api/endpoints");
    if (!res.ok) throw await responseError(res);
    endpointSpec = await res.json();
    const root = $("endpointFields");
    root.replaceChildren();
    for (const [op, spec] of Object.entries(endpointSpec.functions)) {
      const block = makeEl("fieldset", "endpoint-block");
      block.appendChild(makeEl("legend", "", spec.name));
      const grid = makeEl("div", "settings-fields");
      const addField = (key, label, input) => {
        const field = makeEl("label", key === "url" ? "field wide" : "field");
        field.appendChild(makeEl("span", "", label));
        input.id = `endpoint-${op}-${key}`;
        field.appendChild(input);
        grid.appendChild(field);
      };
      const textInput = (type = "text") => {
        const input = makeEl("input");
        input.type = type;
        input.autocomplete = "off";
        input.spellcheck = false;
        return input;
      };
      const url = textInput();
      url.placeholder = "Servidor principal";
      addField("url", "URL o ruta", url);
      const format = makeEl("select");
      for (const [value, label] of Object.entries(spec.formats)) {
        const option = makeEl("option", "", label);
        option.value = value;
        format.appendChild(option);
      }
      addField("format", "Formato", format);
      addField("model", "Modelo (opcional)", textInput());
      addField("api_key", "API key propia (opcional)", textInput("password"));
      if (op === "tts") addField("voice", "Voz (Gufo y OpenAI)", textInput());
      block.appendChild(grid);
      root.appendChild(block);
    }
  }

  function applyEndpoints(endpoints) {
    for (const [op, entry] of Object.entries(endpoints || {})) {
      for (const [key, value] of Object.entries(entry)) {
        const input = $(`endpoint-${op}-${key}`);
        if (input) input.value = value;
      }
    }
  }

  function collectEndpoints() {
    const endpoints = {};
    if (!endpointSpec) return endpoints;
    for (const op of Object.keys(endpointSpec.functions)) {
      endpoints[op] = {};
      for (const key of ["url", "format", "model", "api_key", "voice"]) {
        const input = $(`endpoint-${op}-${key}`);
        if (input) endpoints[op][key] = input.value.trim();
      }
    }
    return endpoints;
  }

  function applyConfigToUI() {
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

    $("setBaseUrl").value = cfg.base_url;
    $("setTimeout").value = cfg.timeout_s;
    $("setApiKey").value = cfg.api_key || "";
    applyEndpoints(cfg.endpoints);
    $("setLangA").value = cfg.language_a;
    $("setLangB").value = cfg.language_b;
    $("setSpeakerA").value = cfg.speaker_a;
    $("setSpeakerB").value = cfg.speaker_b;
    $("setPipeline").value = cfg.pipeline;
    $("setFallback").checked = Boolean(cfg.fallback);
    $("setSubtitles").checked = Boolean(cfg.subtitles);
    $("setAutoTurn").checked = Boolean(cfg.auto_turn);
    $("setVadThreshold").value = cfg.vad_threshold;
    $("vadValue").textContent = Number(cfg.vad_threshold).toFixed(3);
    $("setSilenceMs").value = cfg.silence_ms;
    $("setMinUtterance").value = cfg.min_utterance_ms;
    $("setMaxUtterance").value = cfg.max_utterance_ms;

    setSelectValue("setInputDevice", cfg.input_device || "");
    setSelectValue("setOutputDevice", cfg.output_device || "");

    $("statPipeline").textContent = pipelineTag(cfg.pipeline);
    $("routeEndpoint").textContent = cfg.base_url;
    const routeTitle = document.querySelector("#routeS2st strong");
    if (routeTitle) {
      routeTitle.textContent =
        cfg.pipeline === "local"
          ? "Traducción local"
          : cfg.pipeline === "s2st"
            ? "Traducción S2ST"
            : "Traducción en cascada";
    }
    const routeSmall = $("routeS2stText");
    if (routeSmall && !convo.lastError && !convo.processing && !convo.playing) {
      routeSmall.textContent =
        cfg.pipeline === "local"
          ? "Whisper + Opus-MT + Piper"
          : cfg.pipeline === "s2st"
            ? "Voz a voz directa"
            : "ASR → T2TT → TTS";
    }
    updateLanguageLabels();
    updateModeUI();
    if (!convo.sessionRunning) {
      updateSessionUI();
      updateRouteUI();
    }
  }

  function setSelectValue(id, value) {
    const select = $(id);
    if (!select) return;
    const exists = Array.from(select.options).some((opt) => opt.value === value);
    if (!exists && value) {
      const opt = document.createElement("option");
      opt.value = value;
      opt.textContent = "Dispositivo guardado (no disponible)";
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
      showToast("Usa códigos de idioma como spa, eng o fra.", "error");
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
      showToast(`No se pudo guardar el idioma: ${err.message}`, "error");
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
      await persistConfig(swap, { toast: "Idiomas y voces intercambiados" });
    } catch (err) {
      showToast(`No se pudo intercambiar: ${err.message}`, "error");
    }
  }

  function bindSettings() {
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
        showToast(`No se pudo guardar: ${err.message}`, "error");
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

    $("openAudioSettings").addEventListener("click", () => {
      setTab("settings");
      setTimeout(() => {
        $("setInputDevice").focus();
        $("setInputDevice").scrollIntoView({ block: "center", behavior: "smooth" });
      }, 60);
    });

    $("setVadThreshold").addEventListener("input", (event) => {
      $("vadValue").textContent = Number(event.target.value).toFixed(3);
    });

    $("settingsForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      const saveStatus = $("saveStatus");
      saveStatus.className = "save-status";
      const patch = {
        base_url: $("setBaseUrl").value.trim(),
        timeout_s: Number($("setTimeout").value),
        api_key: $("setApiKey").value.trim(),
        endpoints: collectEndpoints(),
        language_a: normalizeLang($("setLangA").value),
        language_b: normalizeLang($("setLangB").value),
        speaker_a: Number($("setSpeakerA").value),
        speaker_b: Number($("setSpeakerB").value),
        pipeline: $("setPipeline").value,
        fallback: $("setFallback").checked,
        subtitles: $("setSubtitles").checked,
        auto_turn: $("setAutoTurn").checked,
        vad_threshold: Number($("setVadThreshold").value),
        silence_ms: Number($("setSilenceMs").value),
        min_utterance_ms: Number($("setMinUtterance").value),
        max_utterance_ms: Number($("setMaxUtterance").value),
        input_device: $("setInputDevice").value,
        output_device: $("setOutputDevice").value,
      };
      for (const [key, value] of Object.entries(patch)) {
        if (typeof value === "number" && !Number.isFinite(value)) {
          saveStatus.textContent = `Valor inválido en ${key}.`;
          saveStatus.classList.add("is-error");
          return;
        }
      }
      const button = $("saveSettings");
      button.disabled = true;
      try {
        await persistConfig(patch, { toast: "Ajustes guardados" });
        saveStatus.textContent = "Ajustes guardados.";
        refreshHealth(false);
      } catch (err) {
        saveStatus.textContent = `No se pudo guardar: ${err.message}`;
        saveStatus.classList.add("is-error");
        showToast(`No se pudo guardar: ${err.message}`, "error");
      } finally {
        button.disabled = false;
      }
    });

    document.querySelectorAll("[data-preset]").forEach((button) => {
      button.addEventListener("click", async () => {
        if (!endpointSpec) return;
        if (button.dataset.preset !== "gufo") {
          applyEndpoints(endpointSpec.presets[button.dataset.preset]);
          return;
        }
        button.disabled = true;
        try {
          const res = await fetch("/api/endpoints/gufo");
          if (!res.ok) throw await responseError(res);
          const data = await res.json();
          if (data.detected.length) applyEndpoints(data.endpoints);
          showToast(data.message, data.detected.length ? "success" : "error");
        } catch (err) {
          showToast(`No se pudo buscar Gufo: ${err.message}`, "error");
        } finally {
          button.disabled = false;
        }
      });
    });

    $("testConnBtn").addEventListener("click", async () => {
      const detail = $("healthDetail");
      detail.className = "health-detail";
      detail.textContent = "Probando conexión…";
      const button = $("testConnBtn");
      button.disabled = true;
      try {
        const res = await fetch("/api/health", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            base_url: $("setBaseUrl").value.trim(),
            timeout_s: Number($("setTimeout").value),
            api_key: $("setApiKey").value.trim(),
            endpoints: collectEndpoints(),
          }),
        });
        const data = await res.json();
        applyHealthResult(data);
        if (!data.ok) throw new Error(data.error || "sin respuesta");
        showToast("Conexión correcta", "success");
      } catch (err) {
        detail.classList.add("is-error");
        detail.textContent = `Sin conexión: ${err.message}`;
        setConnPill("offline", "Sin conexión", err.message);
        showToast(`Sin conexión: ${err.message}`, "error");
      } finally {
        button.disabled = false;
      }
    });

    $("refreshDevices").addEventListener("click", () => refreshDevices(true));
  }

  // ------------------------------------------------------------- conexión M4T

  function setConnPill(state, text, title) {
    const pill = $("connStatus");
    pill.dataset.state = state;
    $("connText").textContent = text;
    if (title) pill.title = title;
  }

  function applyHealthResult(data) {
    const detail = $("healthDetail");
    if (data && data.ok) {
      const health = data.health || {};
      const modalities = Array.isArray(health.modalities) ? health.modalities.join(" · ") : "";
      setConnPill(
        "online",
        health.model_name ? `M4T ${health.version || "ok"}` : "Conectado",
        (data.endpoints || []).map((item) => `${item.name}: ${item.url}`).join("\n") || data.base_url
      );
      if (detail) {
        detail.className = "health-detail is-ok";
        detail.textContent = [
          health.model_name || "servidores conectados",
          health.status || "ok",
          modalities,
        ].filter(Boolean).join(" · ");
      }
    } else if (data) {
      const error = data.error || "sin respuesta";
      setConnPill("offline", "Sin conexión", error);
      if (detail) {
        detail.className = "health-detail is-error";
        detail.textContent = error;
      }
    }
  }

  async function refreshHealth(showError) {
    if (showError || $("connStatus").dataset.state === "checking") {
      setConnPill("checking", "Comprobando…");
    }
    try {
      const res = await fetch("/api/health", { cache: "no-store" });
      const data = await res.json();
      applyHealthResult(data);
      if (!data.ok && showError) showToast(`Sin conexión: ${data.error || "error"}`, "error");
    } catch (err) {
      setConnPill("offline", "Sin conexión", err.message);
      const detail = $("healthDetail");
      if (detail) {
        detail.className = "health-detail is-error";
        detail.textContent = err.message;
      }
      if (showError) showToast(`No se pudo comprobar la conexión: ${err.message}`, "error");
    }
  }

  // ------------------------------------------------------------- dispositivos

  async function refreshDevices(showToastOnError) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      populateDeviceSelect("setInputDevice", devices.filter((d) => d.kind === "audioinput"), "Micrófono", config.input_device);
      populateDeviceSelect("setOutputDevice", devices.filter((d) => d.kind === "audiooutput"), "Altavoz", config.output_device);
    } catch (err) {
      if (showToastOnError) showToast(`No se pudieron listar los dispositivos: ${err.message}`, "error");
    }
  }

  function populateDeviceSelect(id, devices, fallbackPrefix, configuredValue) {
    const select = $(id);
    const current = select.value;
    const wanted = current || configuredValue || "";
    select.replaceChildren();
    const defaultOpt = document.createElement("option");
    defaultOpt.value = "";
    defaultOpt.textContent = "Sistema / predeterminado";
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
      if (note) note.textContent = "Este navegador no permite elegir salida; se usará la del sistema.";
    }
  }

  // -------------------------------------------------------------- conversación

  function updateModeUI() {
    document.querySelectorAll(".seg-btn[data-mode]").forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.mode === convo.mode);
    });
    const caption = $("deckCaption");
    if (convo.mode === "hands-free") {
      caption.textContent = "Pulsa iniciar, permite el micrófono y habla cuando tu lado esté activo.";
    } else {
      caption.textContent = "Pulsa iniciar y mantén pulsado el botón del lado que habla; al soltar se traduce.";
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
    btnText.textContent = running ? "Detener sesión" : "Iniciar conversación";
    if (btnUse) btnUse.setAttribute("href", running ? "#i-stop" : "#i-mic");

    const padA = $("padA");
    const padB = $("padB");
    const hintA = $("padHintA");
    const hintB = $("padHintB");
    [padA, padB].forEach((pad) => pad.classList.remove("is-active", "is-recording", "is-processing", "is-dimmed"));
    hintA.textContent = "En espera";
    hintB.textContent = "En espera";

    if (!running) {
      if (convo.mode === "ptt") {
        hintA.textContent = "Inicia la sesión para hablar";
        hintB.textContent = "Inicia la sesión para hablar";
      }
      $("turnStatus").textContent = "Listo para empezar";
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
      (side === "a" ? hintA : hintB).textContent = "Traduciendo…";
      (side === "a" ? hintB : hintA).textContent = "Preparando respuesta";
      status.textContent = `Traduciendo turno de ${side.toUpperCase()}…`;
      return;
    }

    if (convo.playing) {
      const sourceSide = otherSide(convo.playingSide || active);
      const sourcePad = sourceSide === "a" ? padA : padB;
      const targetPad = convo.playingSide === "a" ? padA : padB;
      sourcePad.classList.add("is-dimmed");
      targetPad.classList.add("is-active", "is-recording");
      (sourceSide === "a" ? hintA : hintB).textContent = "Turno enviado";
      (convo.playingSide === "a" ? hintA : hintB).textContent = `Reproduciendo · ${convo.playingLang || ""}`;
      status.dataset.tone = convo.playingSide === "a" ? "a" : "b";
      status.textContent = `Escucha ${convo.playingSide === "a" ? "A" : "B"} · ${languageLabel(convo.playingLang)}`;
      return;
    }

    if (convo.capturing) {
      activePad.classList.add("is-active", "is-recording");
      inactivePad.classList.add("is-dimmed");
      activeHint.textContent = convo.mode === "ptt" ? "Grabando… suelta para enviar" : "Escuchando…";
      inactiveHint.textContent = "En espera";
      status.textContent = `Habla ${active.toUpperCase()} · ${languageLabel(sideLang(active))}`;
      return;
    }

    activePad.classList.add("is-active");
    if (convo.mode === "ptt") {
      inactivePad.classList.add("is-dimmed");
      activeHint.textContent = "Mantén pulsado para hablar";
      inactiveHint.textContent = "Siguiente turno";
      status.textContent = `Turno de ${active.toUpperCase()} · mantén pulsado`;
    } else {
      inactivePad.classList.add("is-dimmed");
      activeHint.textContent = "Cuando quieras";
      inactiveHint.textContent = "En espera";
      status.textContent = `Turno de ${active.toUpperCase()} · escuchando`;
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
    setRouteNode("routeMic", running ? "live" : "idle", running ? "abierto · permiso concedido" : "sin permiso");

    if (!running) {
      setRouteNode("routeVad", "idle", "en espera");
    } else if (convo.processing) {
      setRouteNode("routeVad", "done", "turno completado");
    } else if (convo.playing) {
      setRouteNode("routeVad", "idle", "en pausa mientras suena el audio");
    } else if (convo.mode === "ptt") {
      setRouteNode("routeVad", convo.pttHold ? "live" : "live", convo.pttHold ? "grabando voz" : "esperando pulsación");
    } else if (convo.capturing) {
      setRouteNode("routeVad", "live", "voz detectada");
    } else {
      setRouteNode("routeVad", "live", "escuchando el turno activo");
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
        ? "transcribiendo, traduciendo y sintetizando en local"
        : config.pipeline === "s2st"
          ? "enviando a /v1/audio/translations"
          : "ASR → T2TT → TTS en curso";
    if (convo.processing) {
      setRouteNode("routeS2st", "live", pipelineBusyText);
    } else if (convo.lastError) {
      setRouteNode("routeS2st", "error", "falló el último turno");
    } else if (convo.playing) {
      setRouteNode("routeS2st", "done", "traducción recibida");
    } else if (s2stSmall) {
      setRouteNode("routeS2st", "idle", pipelineIdleText);
    }

    if (convo.playing) {
      setRouteNode("routeSpk", "live", `sonando en ${convo.playingLang || "destino"}`);
    } else {
      setRouteNode("routeSpk", "idle", config.output_device ? "salida seleccionada" : "salida del sistema");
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
      throw new Error("este navegador no permite capturar micrófono");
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
        showToast("No se encontró el micrófono guardado; usando el predeterminado.", "error");
        stream = await navigator.mediaDevices.getUserMedia({ audio: baseAudio, video: false });
      } else {
        throw err;
      }
    }
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) {
      stream.getTracks().forEach((track) => track.stop());
      throw new Error("este navegador no soporta Web Audio");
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
          showToast("El micrófono se desconectó.", "error");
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
        showToast(`No se pudo usar la salida elegida: ${err.message}`, "error");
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
        showToast(`No se pudo reproducir el audio: ${err.message}`, "error");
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
      showToast("Espera a que termine la traducción actual.", "error");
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
      showToast("No se detectó voz suficiente; mantén pulsado mientras hablas.", "error");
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
      showToast(`No se pudo abrir el micrófono: ${err.message}`, "error");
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
      showToast(`No se pudo traducir el turno: ${err.message}`, "error");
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
    if (!played) showToast("El navegador no pudo reproducir el audio; pulsa reproducir en el turno.", "error");
    convo.activeSide = config.auto_turn ? targetSide : side;
    convo.cooldownUntil = performance.now() + 260;
    resetTurnBuffers();
    updateSessionUI();
    updateRouteUI();
  }

  async function fetchTranscript(entry, audioBlob, sourceLang, targetLang, translatedText = "") {
    const params = new URLSearchParams({ source_lang: sourceLang, target_lang: targetLang });
    if (translatedText) params.set("translated_text", translatedText);
    entry.setOriginalText("Transcribiendo…", true);
    entry.setTranslatedText("Traduciendo…", true);
    try {
      const res = await fetch(`/api/conversation/transcript?${params}`, {
        method: "POST",
        headers: { "Content-Type": "audio/wav" },
        body: audioBlob,
      });
      if (!res.ok) throw await responseError(res);
      const data = await res.json();
      entry.setOriginalText(data.source_text || "(sin voz detectada)", !data.source_text);
      entry.setTranslatedText(data.translated_text || "(sin traducción)", !data.translated_text);
    } catch (err) {
      entry.setOriginalText(`No se pudo transcribir: ${err.message}`, true);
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
    replay.title = "Reproducir de nuevo";
    replay.setAttribute("aria-label", "Reproducir de nuevo este turno");
    replay.appendChild(svgIcon("i-play"));
    meta.appendChild(replay);
    head.appendChild(meta);

    const texts = makeEl("div", "turn-texts");
    const originalBlock = makeEl("div", "turn-text-block");
    originalBlock.appendChild(makeEl("span", "turn-text-label", `Original · ${languageLabel(sourceLang)}`));
    const originalEl = makeEl("p", "turn-text original");
    originalBlock.appendChild(originalEl);

    const translatedBlock = makeEl("div", "turn-text-block");
    translatedBlock.appendChild(makeEl("span", "turn-text-label", `Traducción · ${languageLabel(targetLang)}`));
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
            showToast("Termina el turno actual antes de reproducir otro.", "error");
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
      entry.setOriginalText(data.needs_transcript ? "Transcribiendo…" : "—", true);
      entry.setTranslatedText(data.needs_transcript ? "Traduciendo…" : "—", true);
    } else {
      originalBlock.hidden = true;
      translatedBlock.hidden = true;
      const note = makeEl("p", "turn-text placeholder", "Audio traducido · subtítulos desactivados");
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
          if (convo.playing) showToast("Espera a que termine el audio o detén la sesión.", "error");
          return;
        }
        if (convo.capturing) {
          if (convo.activeSide === side) return;
          showToast("Espera a que termine el turno actual.", "error");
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
    $("connStatus").addEventListener("click", () => refreshHealth(true));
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
      $("textCount").textContent = `${$("textInput").value.length} caracteres`;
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
        showToast("Traducción copiada", "success");
      } catch (err) {
        showToast(`No se pudo copiar: ${err.message}`, "error");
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
        showToast(`No se pudo sintetizar la voz: ${err.message}`, "error");
      } finally {
        button.disabled = false;
      }
    });
  }

  async function doTranslateText() {
    const text = $("textInput").value.trim();
    if (!text) {
      showToast("Escribe un texto para traducir.", "error");
      $("textInput").focus();
      return;
    }
    const source = normalizeLang($("textLangFrom").value);
    const target = normalizeLang($("textLangTo").value);
    if (!LANG_RE.test(source) || !LANG_RE.test(target)) {
      showToast("Revisa los códigos de idioma de origen y destino.", "error");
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
      output.textContent = `No se pudo traducir: ${err.message}`;
      output.dataset.value = "";
      output.classList.add("is-empty");
      $("copyBtn").disabled = true;
      $("speakBtn").disabled = true;
      showToast(`No se pudo traducir: ${err.message}`, "error");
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
        showToast("Indica un código de idioma de origen válido.", "error");
        return;
      }
      const button = $("asrBtn");
      button.disabled = true;
      showVoiceResult("Transcribiendo…", "", null);
      try {
        const params = new URLSearchParams({ language, filename: selectedFile.name });
        const res = await fetch(`/api/asr?${params}`, {
          method: "POST",
          headers: { "Content-Type": selectedFile.type || "application/octet-stream" },
          body: selectedFile,
        });
        if (!res.ok) throw await responseError(res);
        const data = await res.json();
        showVoiceResult(`Transcripción · ASR (${data.latency_ms} ms)`, data.text || "(sin texto)", null);
      } catch (err) {
        showVoiceResult("Error al transcribir", err.message, null);
        showToast(`No se pudo transcribir: ${err.message}`, "error");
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
        showToast("Revisa los idiomas de origen y destino.", "error");
        return;
      }
      const button = $("s2stBtn");
      button.disabled = true;
      showVoiceResult("Traduciendo voz…", "", null);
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
          `Voz traducida · S2ST ${latency ? `(${latency} ms)` : ""}`,
          `${source} → ${target} · voz ${speaker}`,
          blob
        );
      } catch (err) {
        showVoiceResult("Error al traducir voz", err.message, null);
        showToast(`No se pudo traducir la voz: ${err.message}`, "error");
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
        showToast("Escribe un texto para sintetizar.", "error");
        return;
      }
      if (!LANG_RE.test(language)) {
        showToast("Indica un código de idioma válido.", "error");
        return;
      }
      const button = $("ttsBtn");
      button.disabled = true;
      status.textContent = "Generando voz…";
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
        status.textContent = `Voz lista en ${language} · voz ${speaker} · ${latency} ms`;
      } catch (err) {
        status.textContent = `Error: ${err.message}`;
        showToast(`No se pudo generar la voz: ${err.message}`, "error");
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

  // ------------------------------------------------------------------- init

  function populateLanguages() {
    const datalist = $("lang-list");
    LANGUAGES.forEach(([code, name]) => {
      const option = document.createElement("option");
      option.value = code;
      option.label = name;
      datalist.appendChild(option);
    });
  }

  async function init() {
    populateLanguages();
    bindTabs();
    bindDeck();
    bindText();
    bindVoice();
    bindSettings();
    $("textOutput").classList.add("is-empty");
    try {
      await loadEndpointSpec();
    } catch (err) {
      showToast(`No se pudieron cargar los endpoints: ${err.message}`, "error");
    }
    await loadConfig();
    await Promise.all([refreshHealth(false), refreshDevices(false)]);
    setInterval(() => refreshHealth(false), 15000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
