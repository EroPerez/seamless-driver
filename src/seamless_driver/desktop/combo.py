"""Selector con autocompletado: muestra solo la mejor coincidencia.

Sustituye a Adw.ComboRow (mismo set_model, get_selected, set_selected y
notify::selected). Al escribir se completa el texto y debajo aparece una única
opción; las flechas recorren el resto.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, GObject, Gtk  # noqa: E402

from seamless_driver.i18n import matches  # noqa: E402


class AutoComboRow(Adw.ActionRow):
    __gtype_name__ = "SeamlessAutoComboRow"

    def __init__(self) -> None:
        super().__init__()
        self._labels: list[str] = []
        self._selected = 0
        self._found: list[int] = []
        self._position = 0
        self._updating = False

        self.entry = Gtk.Entry(has_frame=False, xalign=1.0, width_chars=22, max_width_chars=22)
        self.entry.set_valign(Gtk.Align.CENTER)
        self.entry.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY, "pan-down-symbolic")
        self.add_suffix(self.entry)
        self.set_activatable_widget(self.entry)

        self.popover = Gtk.Popover(autohide=False, has_arrow=False, position=Gtk.PositionType.BOTTOM)
        self.popover.set_parent(self.entry)
        box = Gtk.Box(spacing=4)
        self.option = Gtk.Button(can_focus=False, hexpand=True)
        self.option.add_css_class("flat")
        self.option.connect("clicked", lambda *_args: self._accept())
        box.append(self.option)
        self.arrows = []
        for icon, step in (("pan-up-symbolic", -1), ("pan-down-symbolic", 1)):
            button = Gtk.Button(icon_name=icon, can_focus=False)
            button.add_css_class("flat")
            button.connect("clicked", lambda _b, delta=step: self._move(delta))
            box.append(button)
            self.arrows.append(button)
        self.popover.set_child(box)

        self.entry.connect("changed", self._on_changed)
        self.entry.connect("activate", lambda *_args: self._accept())
        self.entry.connect("icon-press", lambda *_args: self._open())
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.entry.add_controller(keys)
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_args: self._open())
        focus.connect("leave", lambda *_args: self._leave())
        self.entry.add_controller(focus)
        click = Gtk.GestureClick()
        click.connect("released", lambda *_args: self._open())
        self.entry.add_controller(click)
        self.connect("destroy", lambda *_args: self.popover.unparent())

    # -- interfaz compatible con Adw.ComboRow ---------------------------------

    def set_model(self, model: Gtk.StringList) -> None:
        self._labels = [model.get_string(i) for i in range(model.get_n_items())]
        self._selected = min(self._selected, max(0, len(self._labels) - 1))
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

    def _set_text(self, text: str) -> None:
        self._updating = True
        self.entry.set_text(text)
        self._updating = False

    def _show_selected(self) -> None:
        label = self._labels[self._selected] if 0 <= self._selected < len(self._labels) else ""
        self._set_text(label)
        self.entry.set_tooltip_text(label)
        self.entry.set_position(0)

    def _show_option(self) -> None:
        if not self._found:
            self.option.set_label("—")
        else:
            self.option.set_label(self._labels[self._found[self._position]])
        for arrow in self.arrows:
            arrow.set_visible(len(self._found) > 1)

    def _open(self) -> None:
        if not self._labels or self.popover.get_visible():
            return
        self._found = list(range(len(self._labels)))
        self._position = self._selected
        self._show_option()
        self.popover.popup()
        shown = self.entry.get_text()
        GLib.idle_add(lambda: self.entry.get_text() == shown and self.entry.select_region(0, -1) and False)

    def _on_changed(self, *_args) -> None:
        if self._updating:
            return
        typed = self.entry.get_text()
        grew = len(typed) > len(getattr(self, "_typed", ""))
        self._typed = typed
        self._found = matches(self._labels, typed)
        self._position = 0
        self._show_option()
        self.popover.popup()
        # Completa en línea solo al escribir, no al borrar.
        if grew and typed and self._found:
            best = self._labels[self._found[0]]
            if best.casefold().startswith(typed.casefold()):
                GLib.idle_add(self._complete, typed, best)

    def _complete(self, typed: str, best: str) -> bool:
        if self.entry.get_text() == typed:
            self._set_text(best)
            self.entry.select_region(len(typed), -1)
        return False

    def _move(self, delta: int) -> None:
        if not self.popover.get_visible():
            self._open()
        if self._found:
            self._position = (self._position + delta) % len(self._found)
            self._show_option()
            self._set_text(self._labels[self._found[self._position]])
            self.entry.select_region(0, -1)

    def _close(self) -> None:
        self._typed = ""
        self.popover.popdown()

    def _accept(self) -> None:
        index = self._found[self._position] if self._found and self.popover.get_visible() else self._selected
        self._close()
        self.set_selected(index)

    def _leave(self) -> None:
        self._close()
        self._show_selected()

    def _on_key(self, _controller, keyval: int, _code: int, _state) -> bool:
        if keyval in (Gdk.KEY_Down, Gdk.KEY_Up):
            self._move(1 if keyval == Gdk.KEY_Down else -1)
            return True
        if keyval == Gdk.KEY_Escape:
            self._close()
            self._show_selected()
            return True
        if keyval == Gdk.KEY_Tab and self.popover.get_visible():
            self._accept()
        return False
