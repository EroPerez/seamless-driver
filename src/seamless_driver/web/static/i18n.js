// Idioma e iconos de la web. Los textos llegan en window.I18N (/api/i18n.js),
// los mismos que usa la app GTK; el español es el texto de origen.
(() => {
  "use strict";

  const { setting = "auto", en = {}, icons = {} } = window.I18N || {};
  const resolve = (value) => (value === "es" || value === "en" ? value
    : (navigator.language || "es").toLowerCase().startsWith("es") ? "es" : "en");
  const lang = resolve(setting);
  document.documentElement.lang = lang;

  function t(text, ...values) {
    const result = lang === "en" ? en[text] || text : text;
    return values.length ? result.replace(/\{(\d+)\}/g, (_, i) => values[i]) : result;
  }

  // Avisos del servicio: la frase entera o «encabezado: motivo» (igual que notice en Python).
  function notice(text) {
    const cut = text.indexOf(": ");
    return en[text] || cut < 0 ? t(text) : t(`${text.slice(0, cut)}: {0}`, notice(text.slice(cut + 2)));
  }

  // Traduce el HTML fijo de la página.
  function translate(root) {
    if (lang === "es") return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const key = node.data.replace(/\s+/g, " ").trim();
      if (en[key]) node.data = node.data.replace(node.data.trim(), en[key]);
    }
    root.querySelectorAll("[title], [placeholder], [aria-label]").forEach((element) => {
      for (const name of ["title", "placeholder", "aria-label"]) {
        const key = element.getAttribute(name);
        if (key && en[key]) element.setAttribute(name, en[key]);
      }
    });
  }

  function iconNode(name) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "sym");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", `#a-${name}`);
    svg.appendChild(use);
    return svg;
  }

  // Pone icono a botones, filas y títulos que aún no tengan uno.
  function decorate(root) {
    const byText = {};
    for (const [text, name] of Object.entries(icons)) byText[t(text)] = name;
    root.querySelectorAll(".btn, .popover button, .section-title").forEach((element) => {
      const name = byText[element.textContent.trim()];
      if (name && !element.querySelector("svg")) element.prepend(iconNode(name));
    });
    root.querySelectorAll(".row-text").forEach((text) => {
      const name = byText[text.firstElementChild?.textContent.trim()];
      const row = text.parentElement;
      if (name && !row.querySelector(":scope > .row-icon")) {
        const icon = iconNode(name);
        icon.classList.add("row-icon");
        row.insertBefore(icon, text);
      }
    });
  }

  window.I18n = {
    lang, t, notice, resolve,
    decimal: lang === "es" ? "," : ".",
    apply(root) { translate(root); decorate(root); },
    decorate,
  };
})();
