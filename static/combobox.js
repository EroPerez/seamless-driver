// <auto-combo>: envuelve un <select> y lo presenta como campo con autocompletado
// que muestra solo la mejor coincidencia (las flechas recorren el resto).
// El <select> sigue guardando el valor y lanzando «change».
(() => {
  "use strict";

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

  const icon = (id) => `<svg class="sym"><use href="#${id}"></use></svg>`;
  let serial = 0;

  class AutoCombo extends HTMLElement {
    connectedCallback() {
      if (this.input) return;
      const select = this.querySelector("select");
      this.select = select;
      select.hidden = true;
      this.found = [];
      this.position = 0;

      const input = this.input = document.createElement("input");
      input.type = "text";
      input.autocomplete = "off";
      input.spellcheck = false;
      input.setAttribute("role", "combobox");
      input.setAttribute("aria-autocomplete", "both");
      input.setAttribute("aria-expanded", "false");
      const name = select.getAttribute("aria-label") || (select.closest("label, .row-item")?.querySelector("span span, span")?.textContent ?? "");
      if (name) input.setAttribute("aria-label", name);

      const list = this.list = document.createElement("div");
      list.className = "combo-list";
      list.hidden = true;
      list.id = `combo-${++serial}`;
      list.setAttribute("role", "listbox");
      input.setAttribute("aria-controls", list.id);
      list.innerHTML = `<button type="button" class="combo-option" role="option" aria-selected="true" tabindex="-1"></button>`
        + `<button type="button" class="combo-step" data-step="-1" tabindex="-1">${icon("a-pan-up")}</button>`
        + `<button type="button" class="combo-step" data-step="1" tabindex="-1">${icon("a-pan-down")}</button>`;

      const arrow = document.createElement("span");
      arrow.className = "combo-arrow";
      arrow.innerHTML = icon("a-pan-down");
      this.append(input, arrow, list);

      // El código existente asigna select.value: hay que reflejarlo en el campo.
      for (const property of ["value", "selectedIndex"]) {
        const native = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, property);
        Object.defineProperty(select, property, {
          get: () => native.get.call(select),
          set: (next) => { native.set.call(select, next); this.show(); },
        });
      }
      new MutationObserver(() => this.show()).observe(select, { childList: true });
      select.addEventListener("change", () => this.show());

      list.addEventListener("mousedown", (event) => event.preventDefault());
      list.querySelector(".combo-option").addEventListener("click", (event) => {
        event.preventDefault();
        this.accept();
      });
      list.querySelectorAll(".combo-step").forEach((button) => button.addEventListener("click", (event) => {
        event.preventDefault();
        this.move(Number(button.dataset.step));
      }));
      input.addEventListener("focus", () => this.open());
      input.addEventListener("click", () => this.open());
      // Soltar el ratón quita la selección y lo escrito se añadiría detrás del
      // valor actual: si no se ha editado, se vuelve a seleccionar entero.
      input.addEventListener("mouseup", (event) => {
        if (input.value !== (select.options[select.selectedIndex]?.textContent ?? "")) return;
        event.preventDefault();
        input.select();
      });
      input.addEventListener("blur", () => { this.close(); this.show(); });
      input.addEventListener("change", (event) => event.stopPropagation());
      input.addEventListener("input", (event) => {
        event.stopPropagation();
        this.type(!String(event.inputType).startsWith("delete"));
      });
      input.addEventListener("keydown", (event) => this.key(event));
      this.show();
    }

    get labels() {
      return Array.from(this.select.options, (option) => option.textContent);
    }

    show() {
      const option = this.select.options[this.select.selectedIndex];
      this.input.value = option ? option.textContent : "";
      this.input.title = this.input.value;
    }

    render() {
      const index = this.found[this.position];
      this.list.querySelector(".combo-option").textContent = index === undefined ? "—" : this.labels[index];
      this.list.querySelectorAll(".combo-step").forEach((button) => { button.hidden = this.found.length < 2; });
    }

    open() {
      if (!this.list.hidden || !this.select.options.length) return;
      this.found = this.labels.map((_, index) => index);
      this.position = Math.max(0, this.select.selectedIndex);
      this.render();
      this.list.hidden = false;
      this.input.setAttribute("aria-expanded", "true");
      const shown = this.input.value;
      // Tras el clic, para que no deshaga la selección; si ya se escribió algo, no se toca.
      requestAnimationFrame(() => { if (this.input.value === shown) this.input.select(); });
    }

    close() {
      this.list.hidden = true;
      this.input.setAttribute("aria-expanded", "false");
    }

    type(complete) {
      const typed = this.input.value;
      this.found = matches(this.labels, typed);
      this.position = 0;
      this.render();
      this.list.hidden = false;
      this.input.setAttribute("aria-expanded", "true");
      const best = this.labels[this.found[0]];
      if (complete && typed && best && best.toLowerCase().startsWith(typed.toLowerCase())) {
        this.input.value = best;
        this.input.setSelectionRange(typed.length, best.length);
      }
    }

    move(delta) {
      if (this.list.hidden) this.open();
      if (!this.found.length) return;
      this.position = (this.position + delta + this.found.length) % this.found.length;
      this.render();
      this.input.value = this.labels[this.found[this.position]];
      this.input.select();
    }

    accept() {
      const index = this.found[this.position];
      const open = !this.list.hidden;
      this.close();
      if (open && index !== undefined && index !== this.select.selectedIndex) {
        this.select.selectedIndex = index;
        this.select.dispatchEvent(new Event("change", { bubbles: true }));
      } else {
        this.show();
      }
    }

    key(event) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        this.move(event.key === "ArrowDown" ? 1 : -1);
      } else if (event.key === "Enter") {
        event.preventDefault();
        this.accept();
      } else if (event.key === "Tab" && !this.list.hidden) {
        this.accept();
      } else if (event.key === "Escape") {
        event.stopPropagation();
        this.close();
        this.show();
      }
    }
  }

  customElements.define("auto-combo", AutoCombo);
})();
