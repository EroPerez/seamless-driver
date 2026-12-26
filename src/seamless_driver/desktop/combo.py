"""Fila con lista desplegable: valor actual a la derecha y todas las opciones al abrir.

Sustituye a Adw.ComboRow (mismo set_model, get_selected, set_selected y
notify::selected). Las listas largas llevan un buscador que ignora acentos y
admite códigos de idioma, algo que la búsqueda de Adw.ComboRow no ofrece.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, GObject, Gtk, Pango  # noqa: E402

from seamless_driver.i18n import _, matches  # noqa: E402

SEARCH_FROM = 9  # opciones a partir de las cuales aparece el buscador
LIST_WIDTH = 340
LIST_HEIGHT = 340

CSS = """
.combo-value > button { font-weight: normal; }
popover.combo-list > contents { padding: 6px; }
popover.combo-list list { background: transparent; }
popover.combo-list list > row {
    min-height: 24px;
    padding: 8px 10px;
    border-radius: 8px;
}
popover.combo-list list > row:selected {
    background-color: alpha(currentColor, 0.1);
    color: inherit;
}
popover.combo-list list > row.current { font-weight: 700; }
popover.combo-list list > row.current image { color: @accent_color; }
"""


class AutoComboRow(Adw.ActionRow):
    __gtype_name__ = "SeamlessAutoComboRow"

    def __init__(self) -> None:
        super().__init__()
        self._labels: list[str] = []
        self._selected = 0
        self._rows: list[Gtk.ListBoxRow] = []
        self._ranks: dict[int, int] = {}
        self._reveal_tick = 0
        self._query = ""  # búsqueda ya aplicada a la lista

        self.value = Gtk.Label(xalign=1.0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=34)
        content = Gtk.Box(spacing=8)
        content.append(self.value)
        content.append(Gtk.Image(icon_name="pan-down-symbolic"))

        self.search = Gtk.SearchEntry(placeholder_text=_("Buscar…"))
        self.search.set_search_delay(0)
        self.search.connect("search-changed", self._on_search)
        self.search.connect("activate", self._on_search_activate)
        self.search.connect("stop-search", lambda *_args: self.popover.popdown())
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_search_key)
        self.search.add_controller(keys)

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE)
        self.list.set_filter_func(lambda row: row.index in self._ranks)
        self.list.set_sort_func(
            lambda a, b: self._ranks.get(a.index, 0) - self._ranks.get(b.index, 0))
        self.list.connect("row-activated", lambda _list, row: self._accept(row))
        empty = Gtk.Label(label=_("Sin resultados"), margin_top=18, margin_bottom=18)
        empty.add_css_class("dim-label")
        self.list.set_placeholder(empty)

        self.scroll = Gtk.ScrolledWindow(
            child=self.list, hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True, max_content_height=LIST_HEIGHT)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, width_request=LIST_WIDTH)
        box.append(self.search)
        box.append(self.scroll)

        self.popover = Gtk.Popover(child=box, has_arrow=False, halign=Gtk.Align.END)
        self.popover.add_css_class("combo-list")
        self.popover.connect("show", lambda *_args: self._on_open())
        self.popover.connect("map", lambda *_args: GLib.idle_add(self._focus_current))

        self.button = Gtk.MenuButton(child=content, popover=self.popover, valign=Gtk.Align.CENTER)
        self.button.add_css_class("flat")
        self.button.add_css_class("combo-value")
        self.add_suffix(self.button)
        self.set_activatable_widget(self.button)
        self.connect("notify::title", lambda *_args: self._show_selected())

    # -- interfaz compatible con Adw.ComboRow ---------------------------------

    def set_model(self, model: Gtk.StringList) -> None:
        labels = [model.get_string(i) for i in range(model.get_n_items())]
        # Los dispositivos se refrescan solos: sin cambios, no se toca la lista abierta.
        if labels != self._labels:
            self._labels = labels
            self._fill()
        self._selected = min(self._selected, max(0, len(labels) - 1))
        self._show_selected()

    def get_selected(self) -> int:
        return self._selected

    def set_selected(self, index: int) -> None:
        changed = index != self._selected
        self._selected = index
        self._show_selected()
        if changed:
            self.notify("selected")

    selected = GObject.Property(
        type=int, default=0,
        getter=get_selected, setter=set_selected,
    )

    # -- interno ---------------------------------------------------------------

    def _fill(self) -> None:
        marked = self.list.get_selected_row()
        marked_text = marked.get_child().get_first_child().get_text() if marked else ""
        for row in self._rows:
            self.list.remove(row)
        self._rows = []
        searchable = len(self._labels) >= SEARCH_FROM
        if not searchable:
            self.search.set_text("")
        self.search.set_visible(searchable)
        self._ranks = self._rank()
        for index, text in enumerate(self._labels):
            line = Gtk.Box(spacing=12)
            line.append(Gtk.Label(
                label=text, xalign=0.0, hexpand=True, wrap=True,
                wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=36))
            line.append(Gtk.Image(icon_name="object-select-symbolic"))
            row = Gtk.ListBoxRow(child=line)
            row.index = index
            row.check = line.get_last_child()
            self._rows.append(row)
            self.list.append(row)
        if self.popover.get_visible():
            order = sorted(self._ranks, key=self._ranks.get)
            self._highlight(next(
                (i for i, index in enumerate(order) if self._labels[index] == marked_text), 0))
            row = self.list.get_selected_row()
            if not searchable and row is not None:
                row.grab_focus()

    def _rank(self) -> dict[int, int]:
        self._query = self.search.get_text()
        found = matches(self._labels, self._query)
        return {index: position for position, index in enumerate(found)}

    def _show_selected(self) -> None:
        text = self._labels[self._selected] if 0 <= self._selected < len(self._labels) else ""
        self.value.set_text(text)
        self.button.set_tooltip_text(text)
        self.button.update_property(
            [Gtk.AccessibleProperty.LABEL], [f"{self.get_title()}: {text}"])
        for row in self._rows:
            current = row.index == self._selected
            row.check.set_opacity(1.0 if current else 0.0)
            (row.add_css_class if current else row.remove_css_class)("current")

    def _refilter(self) -> None:
        self._ranks = self._rank()
        self.list.invalidate_filter()
        self.list.invalidate_sort()

    def _on_open(self) -> None:
        self.search.set_text("")
        self._refilter()
        if 0 <= self._selected < len(self._rows):
            self.list.select_row(self._rows[self._selected])

    def _focus_current(self) -> bool:
        row = self.list.get_selected_row()
        if self.search.get_visible():
            self.search.grab_focus()
        elif row is not None:
            row.grab_focus()
        self._reveal(center=True)
        return False

    def _reveal(self, center: bool = False) -> None:
        """Lleva la lista a la opción marcada en cuanto GTK le haya dado su posición.

        Solo hay un desplazamiento pendiente: con varios, GTK no garantiza el orden.
        """
        if self._reveal_tick:
            self.list.remove_tick_callback(self._reveal_tick)
        frames = [0]

        def tick(*_args) -> bool:
            frames[0] += 1
            if frames[0] < 3:
                return True
            self._reveal_tick = 0
            row = self.list.get_selected_row()
            if row is None or not row.get_mapped():
                return False
            found, bounds = row.compute_bounds(self.list)
            if found:
                view = self.scroll.get_vadjustment()
                top, height, page = bounds.get_y(), bounds.get_height(), view.get_page_size()
                if center:
                    view.set_value(top - (page - height) / 2)
                else:
                    view.clamp_page(top, top + height)
            return False

        self._reveal_tick = self.list.add_tick_callback(tick)

    def _on_search(self, *_args) -> None:
        # GTK avisa con retraso: Intro y las flechas pueden haberla aplicado antes.
        if not self.popover.get_visible() or self.search.get_text() == self._query:
            return
        self._refilter()
        if self.search.get_text():
            self._highlight(0)
        elif 0 <= self._selected < len(self._rows):
            self._highlight(self._selected)

    def _on_search_activate(self, *_args) -> None:
        self._on_search()
        self._accept(self.list.get_selected_row())

    def _highlight(self, position: int) -> None:
        """Marca la opción visible número «position» sin quitar el foco al buscador."""
        order = sorted(self._ranks, key=self._ranks.get)
        if not order:
            self.list.unselect_all()
            return
        row = self._rows[order[max(0, min(position, len(order) - 1))]]
        self.list.select_row(row)
        self._reveal()

    def _on_search_key(self, _controller, keyval: int, _code: int, _state) -> bool:
        step = {Gdk.KEY_Down: 1, Gdk.KEY_Up: -1, Gdk.KEY_Page_Down: 7, Gdk.KEY_Page_Up: -7}.get(keyval)
        if step is None:
            return False
        self._on_search()
        row = self.list.get_selected_row()
        self._highlight(self._ranks.get(row.index, 0) + step if row is not None else 0)
        return True

    def _accept(self, row: Gtk.ListBoxRow | None) -> None:
        if row is None or row.index not in self._ranks:
            return
        self.popover.popdown()
        self.set_selected(row.index)
