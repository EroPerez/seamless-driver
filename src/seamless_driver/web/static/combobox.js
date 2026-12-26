// <auto-combo>: envuelve un <select> y lo presenta como la lista desplegable de
// la app GTK (desktop/combo.py): muestra todas las opciones con la actual
// marcada y, si son muchas, un buscador que ignora acentos y admite códigos.
// El <select> sigue guardando el valor y lanzando «change».
(() => {
  "use strict";

  const SEARCH_FROM = 9; // opciones a partir de las cuales aparece el buscador
  const PAGE = 7;
  const t = window.I18n.t;
  const fold = (text) => text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase().trim();

  // Mismo orden que i18n.matches: código, comienzo, comienzo de palabra, contenido.
  function matches(labels, query) {
    const wanted = fold(query);
    if (!wanted) return labels.map((_, index) => index);
    const found = [];
    labels.forEach((label, index) => {
      const text = fold(label);
      const code = (text.match(/\(([^()]*)\)$/) || [])[1];
      let rank = -1;
      if (wanted === code) rank = 0;
      else if (text.startsWith(wanted)) rank = 1;
      else if (text.split(/[^\p{L}\p{N}]+/u).some((word) => word.startsWith(wanted))) rank = 2;
      else if (text.includes(wanted)) rank = 3;
      if (rank >= 0) found.push([rank, index]);
    });
    return found.sort((a, b) => a[0] - b[0] || a[1] - b[1]).map(([, index]) => index);
  }

  function make(tag, className, html = "") {
    const node = document.createElement(tag);
    node.className = className;
    node.innerHTML = html;
    return node;
  }
  const icon = (id) => `<svg class="sym" aria-hidden="true"><use href="#${id}"></use></svg>`;
  let serial = 0;

  class AutoCombo extends HTMLElement {
    connectedCallback() {
      if (this.button) return;
      const select = this.select = this.querySelector("select");
      select.hidden = true;
      this.name = select.getAttribute("aria-label") || this.closest("label")?.querySelector("span")?.textContent || "";

      this.button = make("button", "combo-button", `<span class="combo-value"></span>${icon("a-pan-down")}`);
      this.button.type = "button";
      this.button.setAttribute("role", "combobox");
      this.button.setAttribute("aria-haspopup", "listbox");
      this.button.setAttribute("aria-expanded", "false");

      // Popover nativo: queda por encima de todo y se cierra al pulsar fuera o con Escape.
      this.panel = make("div", "combo-panel");
      this.panel.popover = "auto";
      this.search = make("input", "combo-search");
      this.search.type = "text";
      this.search.placeholder = t("Buscar…");
      this.search.autocomplete = "off";
      this.search.spellcheck = false;
      this.search.setAttribute("aria-label", t("Buscar…"));
      this.list = make("div", "combo-list");
      this.list.id = `combo-${++serial}`;
      this.list.tabIndex = -1;
      this.list.setAttribute("role", "listbox");
      this.list.setAttribute("aria-label", this.name);
      this.empty = make("div", "combo-empty muted");
      this.empty.textContent = t("Sin resultados");
      this.panel.append(this.search, this.list, this.empty);
      this.button.setAttribute("aria-controls", this.list.id);
      this.search.setAttribute("aria-controls", this.list.id);
      this.button.popoverTargetElement = this.panel;
      // El botón va antes del <select>: así lo activa también el texto de su <label>.
      this.prepend(this.button);
      this.append(this.panel);

      // El código existente asigna select.value: hay que reflejarlo en el botón.
      for (const property of ["value", "selectedIndex"]) {
        const native = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, property);
        Object.defineProperty(select, property, {
          get: () => native.get.call(select),
          set: (next) => { native.set.call(select, next); this.show(); },
        });
      }
      new MutationObserver(() => {
        this.show();
        if (this.isOpen) this.fill(this.active?.textContent);
      }).observe(select, { childList: true });
      select.addEventListener("change", () => this.show());

      this.panel.addEventListener("beforetoggle", (event) => {
        const open = event.newState === "open";
        this.button.setAttribute("aria-expanded", String(open));
        if (!open) return;
        this.search.value = "";
        this.search.hidden = select.options.length < SEARCH_FROM;
        // Con autofocus el navegador enfoca al abrir, sin perder lo que se teclee enseguida.
        this.search.autofocus = !this.search.hidden;
        this.list.autofocus = this.search.hidden;
        this.fill();
        this.place();
      });
      this.panel.addEventListener("toggle", (event) => {
        if (event.newState === "open") this.active?.scrollIntoView({ block: "center" });
      });
      this.reposition = (event) => {
        if (this.isOpen && !this.panel.contains(event.target)) this.place();
      };
      window.addEventListener("scroll", this.reposition, true);
      window.addEventListener("resize", this.reposition);
      this.panel.addEventListener("click", (event) => {
        event.preventDefault(); // dentro de un <label>, volvería a pulsar el botón
        const option = event.target.closest(".combo-option");
        if (option) this.accept(option);
      });
      this.list.addEventListener("pointermove", (event) => {
        const option = event.target.closest(".combo-option");
        if (option && option !== this.active) this.mark(option);
      });
      for (const type of ["input", "change"]) this.panel.addEventListener(type, (event) => event.stopPropagation());
      this.search.addEventListener("input", () => {
        this.fill(this.search.value ? "" : undefined);
        this.active?.scrollIntoView({ block: this.search.value ? "nearest" : "center" });
      });
      this.panel.addEventListener("keydown", (event) => this.key(event));
      this.button.addEventListener("keydown", (event) => {
        if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
        event.preventDefault();
        this.panel.showPopover();
      });
      this.show();
    }

    disconnectedCallback() {
      window.removeEventListener("scroll", this.reposition, true);
      window.removeEventListener("resize", this.reposition);
    }

    get isOpen() {
      return this.panel.matches(":popover-open");
    }

    show() {
      const text = this.select.options[this.select.selectedIndex]?.textContent ?? "";
      this.button.firstElementChild.textContent = text;
      this.button.title = text;
      this.button.setAttribute("aria-label", this.name ? `${this.name}: ${text}` : text);
    }

    // Rellena la lista y marca la opción «wanted»: por defecto la actual; si no está, la primera.
    fill(wanted) {
      const labels = Array.from(this.select.options, (option) => option.textContent);
      const current = this.select.selectedIndex;
      this.list.replaceChildren(...matches(labels, this.search.value).map((index) => {
        const option = make("div", "combo-option", `<span></span>${icon("a-object-select")}`);
        option.firstElementChild.textContent = labels[index];
        option.id = `${this.list.id}-${index}`;
        option.dataset.index = index;
        option.setAttribute("role", "option");
        option.setAttribute("aria-selected", String(index === current));
        return option;
      }));
      const options = Array.from(this.list.children);
      this.empty.hidden = options.length > 0;
      this.mark(options.find((option) => (wanted === undefined ? Number(option.dataset.index) === current
        : option.textContent === wanted)) || options[0]);
    }

    mark(option) {
      this.active?.classList.remove("is-active");
      this.active = option;
      option?.classList.add("is-active");
      for (const node of [this.search, this.list]) {
        if (option) node.setAttribute("aria-activedescendant", option.id);
        else node.removeAttribute("aria-activedescendant");
      }
    }

    // Debajo del campo o, si no cabe, encima.
    place() {
      const box = this.button.getBoundingClientRect();
      const margin = 8;
      const width = Math.min(Math.max(box.width, 300), window.innerWidth - 2 * margin);
      const left = this.classList.contains("combo") ? box.right - width : box.left;
      const below = window.innerHeight - box.bottom - 4 - margin;
      const above = box.top - 4 - margin;
      const up = below < 260 && above > below;
      Object.assign(this.panel.style, {
        width: `${width}px`,
        left: `${Math.max(margin, Math.min(left, window.innerWidth - width - margin))}px`,
        top: up ? "auto" : `${box.bottom + 4}px`,
        bottom: up ? `${window.innerHeight - box.top + 4}px` : "auto",
        maxHeight: `${Math.max(120, Math.min(390, up ? above : below))}px`,
      });
    }

    accept(option) {
      const index = Number(option.dataset.index);
      this.panel.hidePopover();
      if (index === this.select.selectedIndex) return;
      this.select.selectedIndex = index;
      this.select.dispatchEvent(new Event("change", { bubbles: true }));
    }

    key(event) {
      const options = Array.from(this.list.children);
      const position = options.indexOf(this.active);
      const last = options.length - 1;
      const target = { ArrowDown: position + 1, ArrowUp: position - 1, PageDown: position + PAGE, PageUp: position - PAGE,
        // En el buscador, Inicio y Fin mueven el cursor del texto.
        ...(this.search.value ? {} : { Home: 0, End: last }) }[event.key];
      if (target !== undefined) {
        event.preventDefault();
        if (last < 0) return;
        this.mark(options[Math.max(0, Math.min(target, last))]);
        this.active.scrollIntoView({ block: "nearest" });
      } else if (event.key === "Enter" || (event.key === " " && this.search.hidden)) {
        event.preventDefault();
        if (this.active) this.accept(this.active);
      } else if (event.key === "Tab") {
        this.panel.hidePopover();
      }
    }
  }

  customElements.define("auto-combo", AutoCombo);
})();
