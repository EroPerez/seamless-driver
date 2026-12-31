#!/usr/bin/env python3
"""App de escritorio GTK4 + libadwaita para Seamless Driver.

Se conecta al servicio local (``daemon.py``, por defecto en
``http://127.0.0.1:8766``), lo arranca si hace falta y muestra el estado del
puente de voz manos libres, los dispositivos virtuales de PipeWire y una
ventana flotante de subtítulos durante la llamada.
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

if __package__ in (None, ""):  # ejecutado como archivo: importar desde src/
    _sys.path[0] = str(_Path(__file__).resolve().parents[2])

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from seamless_driver.paths import PACKAGE, ROOT
from seamless_driver import i18n
from seamless_driver.desktop.combo import CSS as COMBO_CSS, AutoComboRow
from seamless_driver.i18n import ICONS, UI_LANGUAGES, _, notice
from seamless_driver.core.config import (  # noqa: E402
    ConfigStore,
    caption_groups,
    caption_text,
    LANG_NAMES_ES,
    LANGUAGES,
)
from seamless_driver.engines import local, openvoice
from seamless_driver.engines.catalog import ENGINES, LANGUAGE_INFO, NEUTTS_VOICES

# Antes que las constantes del módulo: sus textos se traducen al importarlo.
try:
    _saved = ConfigStore().get()
except (OSError, ValueError):
    _saved = {"ui_language": "auto", "language_a": "spa", "language_b": "eng"}
i18n.set_language(_saved["ui_language"])
LANG_NAMES = LANG_NAMES_ES if i18n.current() == "es" else LANGUAGES

APP_ID = "io.github.seamlessdriver.App"
VERSION = "3.3.0"
DAEMON_HOST = "127.0.0.1"
DAEMON_PORT = int(os.environ.get("SEAMLESS_DRIVER_DAEMON_PORT", "8766"))
DAEMON_URL = f"http://{DAEMON_HOST}:{DAEMON_PORT}"

SIDE_TITLES = {"a": _("Tú"), "b": _("Persona remota")}
SIDE_HINTS = {
    "a": _("Tu micrófono físico → micrófono virtual de la llamada"),
    "b": _("Altavoz virtual de la llamada → tus auriculares o altavoces"),
}
SIDE_BADGES = {"a": _("Tú"), "b": _("Persona remota")}
STATE_LABELS = {
    "idle": _("En espera"),
    "listening": _("Escuchando"),
    "capturing": _("Detectando voz"),
    "processing": _("Traduciendo"),
    "speaking": _("Reproduciendo"),
}
TURN_STATUS_LABELS = {
    "processing": _("Procesando voz…"),
    "cancelled": _("Cancelado por interrupción"),
}
PILL_KINDS = ("ok", "warn", "error", "idle", "accent")
DEVICE_ROW_NAMES = ("Seamless Driver Mic", "Seamless Driver Call")
OVERLAP_OPTIONS = ["wait", "mix", "interrupt"]

READY_LANGUAGES = local.ready_languages()
# Los instalados y los ya elegidos; sin ninguno instalado, todos.
LANG_OPTIONS: list[str] = sorted(
    {*(READY_LANGUAGES or LANGUAGES), _saved["language_a"], _saved["language_b"]},
    key=lambda code: LANG_NAMES[code].lower(),
)

CSS = """
.card {
    background-color: alpha(@card_bg_color, 0.96);
    border: 1px solid alpha(@borders, 0.55);
    border-radius: 16px;
    padding: 18px;
}
.hero-card {
    padding: 22px;
}
.hero-title {
    font-size: 1.55em;
    font-weight: 800;
}
.section-title {
    font-size: 1.1em;
    font-weight: 800;
}
.pill {
    border-radius: 999px;
    padding: 4px 12px;
    font-size: 0.88em;
    font-weight: 700;
}
.status-ok { background-color: @success_bg_color; color: @success_fg_color; }
.status-warn { background-color: @warning_bg_color; color: @warning_fg_color; }
.status-error { background-color: @error_bg_color; color: @error_fg_color; }
.status-accent { background-color: @accent_bg_color; color: @accent_fg_color; }
.status-idle {
    background-color: alpha(@window_fg_color, 0.08);
    color: @window_fg_color;
}
.muted { opacity: 0.68; }
.error-text { color: #e01b24; }
.device-card {
    padding: 16px;
}
.device-name {
    font-weight: 800;
    font-size: 1.04em;
}
.side-panel {
    padding: 18px;
}
.side-title {
    font-weight: 800;
    font-size: 1.08em;
}
.side-badge {
    border-radius: 999px;
    padding: 2px 10px;
    font-size: 0.82em;
    font-weight: 800;
}
.side-a-badge {
    background-color: alpha(@accent_bg_color, 0.20);
    color: @accent_color;
}
.side-b-badge {
    background-color: alpha(#e66100, 0.20);
    color: #c2410c;
}
progressbar.level-bar { min-height: 10px; }
progressbar.level-bar > trough {
    min-height: 10px;
    border-radius: 999px;
    border: none;
    background-color: alpha(@window_fg_color, 0.10);
}
progressbar.level-bar > trough > progress {
    min-height: 10px;
    border-radius: 999px;
    background-image: none;
}
progressbar.meter-a > trough > progress { background-color: @accent_bg_color; }
progressbar.meter-b > trough > progress { background-color: #e66100; }
.turn-card {
    background-color: alpha(@view_bg_color, 0.72);
    border: 1px solid alpha(@borders, 0.42);
    border-radius: 12px;
    padding: 12px 14px;
}
.turn-translation {
    font-size: 1.05em;
    font-weight: 700;
}
.turn-source {
    font-size: 0.94em;
}
.subtitle-card {
    padding: 26px 28px;
    min-height: 150px;
}
.caption-meta {
    font-weight: 700;
    color: @accent_color;
}
.caption-translation {
    font-size: 1.55em;
    font-weight: 800;
}
.caption-source {
    font-size: 1em;
    opacity: 0.72;
}
.floating-surface {
    background-color: #131318;
    padding: 10px 18px 12px;
}
.floating-meta { font-weight: 700; font-size: 0.86em; }
.floating-state { color: rgba(255, 255, 255, 0.60); font-weight: 700; font-size: 0.86em; }
.floating-previous { color: rgba(255, 255, 255, 0.42); }
.floating-translation { color: #ffffff; font-weight: 800; }
.floating-source { color: rgba(255, 255, 255, 0.62); }
.side-a-caption { color: #62a0ea; }
.side-b-caption { color: #ffa348; }
.kbd-chip {
    background-color: alpha(@window_fg_color, 0.08);
    border-radius: 8px;
    padding: 2px 8px;
    font-family: monospace;
    font-size: 0.92em;
}
"""


class DaemonRequestError(RuntimeError):
    """Error al hablar con el servicio local de Seamless Driver."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class DaemonClient:
    def __init__(self, base_url: str = DAEMON_URL) -> None:
        self.base_url = base_url.rstrip("/")

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float = 1.5,
    ) -> dict[str, Any]:
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{self.base_url}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            message = _('el servicio local respondió {0}', exc.code)
            try:
                body = json.loads(exc.read().decode("utf-8"))
                if isinstance(body, dict) and body.get("error"):
                    message = str(body["error"])
            except Exception:
                pass
            finally:
                exc.close()
            raise DaemonRequestError(message, exc.code) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise DaemonRequestError(_('No se puede conectar con el servicio local: {0}', reason)) from exc
        if not raw:
            return {}
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DaemonRequestError(_("respuesta inválida del servicio local")) from exc
        if not isinstance(body, dict):
            raise DaemonRequestError(_("respuesta inesperada del servicio local"))
        return body


def _box(
    orientation: Gtk.Orientation = Gtk.Orientation.VERTICAL,
    spacing: int = 0,
    css: str | None = None,
) -> Gtk.Box:
    box = Gtk.Box(orientation=orientation, spacing=spacing)
    if css:
        for name in css.split():
            box.add_css_class(name)
    return box


def _label(
    text: str = "",
    *,
    css: str | None = None,
    wrap: bool = False,
    xalign: float | None = None,
) -> Gtk.Label:
    label = Gtk.Label(label=text)
    if wrap:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if xalign is not None:
        label.set_xalign(xalign)
    if css:
        for name in css.split():
            label.add_css_class(name)
    return label


def _lang_label(code: str) -> str:
    name = LANG_NAMES.get(code) or LANGUAGES.get(code) or code
    return f"{name} ({code})"


def _lang_short(code: str) -> str:
    return LANG_NAMES.get(code) or LANGUAGES.get(code) or code


def _format_latency(ms: Any) -> str:
    if not isinstance(ms, (int, float)):
        return _("Sin respuestas todavía")
    if ms >= 1000:
        return _('Última respuesta: {0} s', format(ms / 1000, '.1f')).replace(".", ",")
    return _('Última respuesta: {0} ms', int(ms))


def _format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours} h {minutes} min"
    if minutes:
        return f"{minutes} min {secs} s"
    return f"{secs} s"


def _status_kind(kind: str) -> str:
    return kind if kind in PILL_KINDS else "idle"


class SeamlessDesktopApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.client = DaemonClient()
        self.state: dict[str, Any] | None = None
        self.config: dict[str, Any] = {}
        self.config_loaded = False
        self.daemon_connected = False
        self.daemon_error = ""
        self.last_devices: dict[str, list[dict[str, str]]] = {
            "microphones": [],
            "outputs": [],
        }
        self.devices_signature: tuple[Any, ...] = ()
        self.virtual: dict[str, Any] = {}
        self.window: Adw.ApplicationWindow | None = None
        self.float_window: Gtk.Window | None = None
        self.about_window: Adw.AboutWindow | None = None
        self.toast_overlay: Adw.ToastOverlay | None = None
        self.save_status_label: Gtk.Label | None = None

        self._loading = False
        self._loading_devices = False
        self._float_enabled = True
        self._float_dismissed = False
        self._loading_float = False
        self._float_visible = False
        self._bridge_pending = False
        self._save_timeout_id = 0
        self._save_inflight = False
        self._pending_save_again = False
        self._last_turns_sig: Any = None
        self._turns: list[dict[str, Any]] = []
        self._last_bridge: dict[str, Any] = {}

        self._stop_event = threading.Event()
        self._daemon_lock = threading.Lock()
        self._spawned_proc: subprocess.Popen[bytes] | None = None
        self._next_daemon_attempt = 0.0
        self._threads_started = False
        self._code_version = self._installed_version()
        self.restart_requested = False
        self.tools_window = None

        self.connect("activate", self._on_activate)
        self.connect("shutdown", self._on_shutdown)

    # -- ciclo de vida ---------------------------------------------------------

    @staticmethod
    def _installed_version() -> int:
        try:
            return Path(__file__).stat().st_mtime_ns
        except OSError:
            return 0

    def _on_activate(self, _app: Adw.Application) -> None:
        # Cerrar la ventana solo la oculta: sin esto, reabrir la app tras una
        # actualización seguiría mostrando la versión anterior.
        if self.window is not None and self._installed_version() != self._code_version:
            self.restart_requested = True
            self.quit()
            return
        if self.window is None:
            self._build_css()
            self._build_window()
        assert self.window is not None
        self.window.present()
        if not self._threads_started:
            self._threads_started = True
            threading.Thread(
                target=self._poll_loop, name="seamless-ui-poll", daemon=True
            ).start()

    def _on_shutdown(self, _app: Adw.Application) -> None:
        if self.tools_window is not None:
            self.tools_window.shutdown()
        self._stop_event.set()

    def _build_css(self) -> None:
        provider = Gtk.CssProvider()
        try:
            provider.load_from_string(CSS + COMBO_CSS)
        except GLib.Error as exc:  # pragma: no cover - solo si el tema falla
            print(f"[seamless-driver] aviso CSS: {exc}", file=sys.stderr)
            return
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    # -- notificaciones --------------------------------------------------------

    def _toast(self, text: str, timeout: int = 3) -> None:
        if self.toast_overlay is None:
            return
        toast = Adw.Toast.new(text)
        toast.set_timeout(timeout)
        self.toast_overlay.add_toast(toast)

    @staticmethod
    def _set_pill(label: Gtk.Label, text: str, kind: str) -> None:
        label.set_text(text)
        for name in PILL_KINDS:
            label.remove_css_class(f"status-{name}")
        label.add_css_class(f"status-{_status_kind(kind)}")

    def _set_save_status(self, text: str, *, error: bool = False) -> None:
        if self.save_status_label is None:
            return
        self.save_status_label.set_text(text)
        if error:
            self.save_status_label.add_css_class("error-text")
        else:
            self.save_status_label.remove_css_class("error-text")

    # -- construcción de la ventana -------------------------------------------

    def _build_window(self) -> None:
        self.toast_overlay = None

        window = Adw.ApplicationWindow(application=self)
        window.set_title("Seamless Driver")
        window.set_default_size(1120, 820)
        window.set_size_request(760, 580)
        window.set_hide_on_close(True)
        self.window = window

        self.stack = Adw.ViewStack()
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)

        call_page = self._build_call_page()
        subtitles_page = self._build_subtitles_page()
        system_page = self._build_system_page()
        settings_page = self._build_settings_page()

        page = self.stack.add_titled(call_page, "call", _("Llamada"))
        page.set_icon_name("audio-headset-symbolic")
        page = self.stack.add_titled(subtitles_page, "subtitles", _("Subtítulos"))
        page.set_icon_name("format-justify-left-symbolic")
        page = self.stack.add_titled(system_page, "system", _("Sistema"))
        page.set_icon_name("emblem-system-symbolic")
        page = self.stack.add_titled(settings_page, "settings", _("Ajustes"))
        page.set_icon_name("preferences-system-symbolic")

        switcher = Adw.ViewSwitcher()
        switcher.set_stack(self.stack)
        switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)

        header = Adw.HeaderBar()
        header.set_title_widget(switcher)
        self.header_pill = _label(_("Iniciando…"), css="pill status-idle")
        self.header_pill.set_valign(Gtk.Align.CENTER)
        header.pack_end(self.header_pill)
        menu_button = Gtk.MenuButton()
        menu_button.set_icon_name("open-menu-symbolic")
        menu_button.set_tooltip_text(_("Menú principal"))
        menu_button.set_primary(True)
        menu_button.set_menu_model(self._build_menu())
        header.pack_end(menu_button)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(self.stack)

        overlay = Adw.ToastOverlay()
        overlay.set_child(toolbar)
        self.toast_overlay = overlay
        window.set_content(overlay)

        self._add_icons(self.stack)
        self._build_float_window()
        self._register_actions()
        self._apply_offline(_("Iniciando el servicio local…"))

    def _add_icons(self, widget: Gtk.Widget) -> None:
        """Pone icono a las filas, botones y títulos que figuran en i18n.ICONS."""
        names = {_(text): f"{icon}-symbolic" for text, icon in ICONS.items()}
        pending = [widget]
        while pending:
            node = pending.pop()
            child = node.get_first_child()
            while child is not None:
                pending.append(child)
                child = child.get_next_sibling()
            # La cabecera interna de un desplegable repite su título: un solo icono.
            outer = node.get_parent() and node.get_parent().get_ancestor(Adw.ExpanderRow)
            if outer and isinstance(node, Adw.PreferencesRow) and outer.get_title() == node.get_title():
                continue
            if isinstance(node, Adw.PreferencesRow) and node.get_title() in names:
                node.add_prefix(Gtk.Image.new_from_icon_name(names[node.get_title()]))
            elif isinstance(node, Gtk.Button) and node.get_label() in names:
                self._set_button(node, node.get_label(), names[node.get_label()])
            elif (isinstance(node, Gtk.Label) and node.has_css_class("section-title")
                    and node.get_label() in names and isinstance(node.get_parent(), Gtk.Box)):
                parent = node.get_parent()
                line = Gtk.Box(spacing=8, hexpand=node.get_hexpand())
                line.append(Gtk.Image.new_from_icon_name(names[node.get_label()]))
                parent.insert_child_after(line, node)
                parent.remove(node)
                line.append(node)

    @staticmethod
    def _set_button(button: Gtk.Button, label: str, icon_name: str) -> None:
        content = Adw.ButtonContent(label=label, icon_name=icon_name)
        content.set_halign(Gtk.Align.CENTER)
        button.set_child(content)

    def _build_menu(self) -> Gio.Menu:
        menu = Gio.Menu()
        tools = Gio.Menu()
        tools.append(_("Conversación en este equipo"), "app.tool('live')")
        tools.append(_("Traducir texto"), "app.tool('text')")
        tools.append(_("Archivos y voz"), "app.tool('voice')")
        menu.append_section(None, tools)
        section = Gio.Menu()
        section.append(_("Acerca de Seamless Driver"), "app.about")
        section.append(_("Salir de la interfaz"), "app.quit")
        menu.append_section(None, section)
        return menu

    def openvoice_languages(self) -> list[str]:
        return openvoice.ready_languages({"openvoice_checkpoints": "", **self.config})

    def _render_openvoice(self) -> None:
        ready = self.openvoice_languages()
        self.openvoice_button.set_sensitive(bool(ready))
        self.row_openvoice.set_subtitle(
            _("Lee cualquier texto con la grabación de referencia de arriba (más de 5 segundos de voz). No cambia las llamadas. Idiomas: {0}.",
              ", ".join(LANG_NAMES[code] for code in ready))
            if ready else _("OpenVoice no está instalado. Repite la instalación con --with-openvoice."))

    def _show_tool(self, name: str) -> None:
        if self.tools_window is None:
            # Aquí dentro: audio_bridge solo hace falta si se usan las herramientas.
            from seamless_driver.desktop.tools import ToolsWindow
            self.tools_window = ToolsWindow(self, self.client.base_url, LANG_OPTIONS, self.language_labels)
        self.tools_window.show_tool(name)

    def _register_actions(self) -> None:
        tool_action = Gio.SimpleAction.new("tool", GLib.VariantType.new("s"))
        tool_action.connect("activate", lambda _a, value: self._show_tool(value.get_string()))
        self.add_action(tool_action)

        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Primary>q"])

        about_action = Gio.SimpleAction.new("about", None)
        about_action.connect("activate", lambda *_: self._show_about())
        self.add_action(about_action)

    def _show_about(self) -> None:
        about = Adw.AboutWindow(
            transient_for=self.window,
            modal=True,
            application=self,
            title=_("Acerca de Seamless Driver"),
            application_name="Seamless Driver",
            application_icon=APP_ID,
            version=VERSION,
            developer_name=_("Proyecto Seamless Driver"),
            comments=(
                _("Puente de voz manos libres para llamadas. Traduce la conversación en "
                "ambos sentidos con modelos que funcionan en este equipo, sin conexión.")
            ),
            license_type=Gtk.License.MIT_X11,
        )
        about.present()
        self.about_window = about

    # -- página Llamada --------------------------------------------------------

    def _build_call_page(self) -> Gtk.Widget:
        content = _box(spacing=18)
        content.set_margin_top(22)
        content.set_margin_bottom(26)
        content.set_margin_start(24)
        content.set_margin_end(24)

        # Tarjeta principal
        hero = _box(spacing=14, css="card hero-card")
        hero_row = _box(Gtk.Orientation.HORIZONTAL, 18)
        hero_text = _box(spacing=6)
        hero_text.set_hexpand(True)
        self.hero_title = _label(_("Puente detenido"), css="hero-title", xalign=0.0)
        self.hero_desc = _label(
            _("Inicia el puente para traducir tu voz y la de la persona remota."),
            css="muted",
            wrap=True,
            xalign=0.0,
        )
        self.hero_api_label = _label(_("Motores locales: comprobando…"), css="muted", wrap=True, xalign=0.0)
        hero_text.append(self.hero_title)
        hero_text.append(self.hero_desc)
        hero_text.append(self.hero_api_label)
        self.bridge_button = Gtk.Button.new_with_label(_("Iniciar puente"))
        self.bridge_button.add_css_class("suggested-action")
        self.bridge_button.add_css_class("pill")
        self.bridge_button.set_valign(Gtk.Align.CENTER)
        self.bridge_button.set_size_request(170, 46)
        self.bridge_button.connect("clicked", self._on_bridge_clicked)
        self.mute_button = Gtk.Button()
        self._set_button(self.mute_button, _("Apagar micrófono"), "microphone-sensitivity-high-symbolic")
        self.mute_button.add_css_class("pill")
        self.mute_button.set_valign(Gtk.Align.CENTER)
        self.mute_button.set_size_request(190, 46)
        self.mute_button.connect("clicked", self._on_mute_clicked)
        hero_row.append(hero_text)
        hero_row.append(self.mute_button)
        hero_row.append(self.bridge_button)
        hero.append(hero_row)
        self.hero_error_label = _label("", css="error-text", wrap=True, xalign=0.0)
        self.hero_error_label.set_visible(False)
        hero.append(self.hero_error_label)
        content.append(hero)

        # Cómo conectar la app de llamadas
        guide = _box(spacing=10, css="card")
        guide.append(_label(_("Cómo usarlo en tu llamada"), css="section-title", xalign=0.0))
        guide.append(
            _label(
                _("1. Inicia el puente y elige en Zoom, Meet, Discord o el navegador "
                "los dispositivos virtuales:"),
                wrap=True,
                xalign=0.0,
            )
        )
        devices_row = _box(Gtk.Orientation.HORIZONTAL, 14)
        devices_row.set_homogeneous(True)
        mic_card = _box(spacing=4, css="card device-card")
        mic_card.append(_label(_("Micrófono de la llamada"), css="muted", xalign=0.0))
        mic_card.append(_label("Seamless Driver Mic", css="device-name", xalign=0.0))
        mic_card.append(
            _label(
                _("La app de llamadas captura aquí tu voz traducida."),
                css="muted",
                wrap=True,
                xalign=0.0,
            )
        )
        call_card = _box(spacing=4, css="card device-card")
        call_card.append(_label(_("Altavoz de la llamada"), css="muted", xalign=0.0))
        call_card.append(_label("Seamless Driver Call", css="device-name", xalign=0.0))
        call_card.append(
            _label(
                _("La app de llamadas envía aquí la voz remota; el puente la escucha y traduce."),
                css="muted",
                wrap=True,
                xalign=0.0,
            )
        )
        devices_row.append(mic_card)
        devices_row.append(call_card)
        guide.append(devices_row)
        self.physical_summary_label = _label("", css="muted", wrap=True, xalign=0.0)
        guide.append(self.physical_summary_label)
        guide.append(
            _label(
                _("2. Habla con naturalidad: la detección de voz (VAD) cierra cada frase "
                "y reproduce la traducción en el otro lado. Si empiezas a hablar mientras "
                "suena la voz remota, su traducción espera a que termines."),
                wrap=True,
                xalign=0.0,
                css="muted",
            )
        )
        content.append(guide)

        # Paneles de los dos lados
        sides_row = _box(Gtk.Orientation.HORIZONTAL, 14)
        sides_row.set_homogeneous(True)
        self.side_widgets: dict[str, dict[str, Gtk.Widget]] = {}
        for side in ("a", "b"):
            panel = _box(spacing=9, css="card side-panel")
            head = _box(Gtk.Orientation.HORIZONTAL, 8)
            title_row = _box(Gtk.Orientation.HORIZONTAL, 8)
            badge = _label(SIDE_BADGES[side], css=f"side-badge side-{side}-badge")
            badge.set_valign(Gtk.Align.CENTER)
            title = _label(SIDE_TITLES[side], css="side-title")
            title_row.append(badge)
            title_row.append(title)
            title_row.set_hexpand(True)
            state_label = _label(_("En espera"), css="pill status-idle")
            state_label.set_valign(Gtk.Align.CENTER)
            head.append(title_row)
            head.append(state_label)
            panel.append(head)
            lang_label = _label("", css="muted", xalign=0.0)
            panel.append(lang_label)
            level = Gtk.ProgressBar()
            level.set_show_text(False)
            level.set_fraction(0.0)
            level.add_css_class("level-bar")
            level.add_css_class(f"meter-{side}")
            panel.append(level)
            hint = _label(SIDE_HINTS[side], css="muted", wrap=True, xalign=0.0)
            panel.append(hint)
            if side == "a":
                self.voice_note = _label("", css="muted", wrap=True, xalign=0.0)
                panel.append(self.voice_note)
            latency = _label(_("Sin respuestas todavía"), css="muted", xalign=0.0)
            panel.append(latency)
            side_error = _label("", css="error-text", wrap=True, xalign=0.0)
            side_error.set_visible(False)
            panel.append(side_error)
            sides_row.append(panel)
            self.side_widgets[side] = {
                "state": state_label,
                "lang": lang_label,
                "level": level,
                "latency": latency,
                "error": side_error,
            }
        content.append(sides_row)

        # Historial / subtítulos en vivo
        history_head = _box(Gtk.Orientation.HORIZONTAL, 10)
        history_title = _label(_("Historial de la llamada"), css="section-title", xalign=0.0)
        history_title.set_hexpand(True)
        self.clear_turns_button = Gtk.Button.new_with_label(_("Limpiar historial"))
        self.clear_turns_button.add_css_class("flat")
        self.clear_turns_button.connect("clicked", self._on_clear_turns)
        history_head.append(history_title)
        history_head.append(self.clear_turns_button)
        content.append(history_head)
        self.turns_box = _box(spacing=10)
        content.append(self.turns_box)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        clamp = Adw.Clamp()
        clamp.set_maximum_size(980)
        clamp.set_tightening_threshold(700)
        clamp.set_child(content)
        scroll.set_child(clamp)
        return scroll

    # -- página Subtítulos -----------------------------------------------------

    def _build_subtitles_page(self) -> Gtk.Widget:
        content = _box(spacing=18)
        content.set_margin_top(22)
        content.set_margin_bottom(26)
        content.set_margin_start(24)
        content.set_margin_end(24)

        card = _box(spacing=10, css="card subtitle-card")
        self.big_meta = _label(_("Subtítulos en vivo"), css="caption-meta", xalign=0.0)
        self.big_translation = _label(
            _("Aún no hay voz traducida."),
            css="caption-translation",
            wrap=True,
            xalign=0.0,
        )
        self.big_source = _label(
            _("Cuando alguno de los dos hable, verás aquí la traducción."),
            css="caption-source",
            wrap=True,
            xalign=0.0,
        )
        card.append(self.big_meta)
        card.append(self.big_translation)
        card.append(self.big_source)
        content.append(card)

        boxed = Gtk.ListBox()
        boxed.add_css_class("boxed-list")
        boxed.set_selection_mode(Gtk.SelectionMode.NONE)
        self.float_switch = Adw.SwitchRow()
        self.float_switch.set_title(_("Ventana flotante de subtítulos"))
        self.float_switch.set_subtitle(
            _("Muestra una ventana compacta con la traducción en tiempo real "
            "mientras el puente esté activo.")
        )
        self._loading_float = True
        self.float_switch.set_active(True)
        self._loading_float = False
        self.float_switch.connect("notify::active", self._on_float_switch)
        boxed.append(self.float_switch)
        content.append(boxed)

        note = _box(spacing=6, css="card")
        note.append(_label(_("Consejo para GNOME Wayland"), css="section-title", xalign=0.0))
        note.append(
            _label(
                _("En GNOME Wayland el compositor decide qué ventana queda por encima "
                "de las demás. La ventana flotante permanece abierta y se actualiza "
                "durante la llamada; si tu escritorio ofrece «Siempre encima» en el "
                "menú de la ventana, actívalo para mantenerla visible sobre la app "
                "de llamadas."),
                css="muted",
                wrap=True,
                xalign=0.0,
            )
        )
        content.append(note)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        clamp = Adw.Clamp()
        clamp.set_maximum_size(900)
        clamp.set_tightening_threshold(700)
        clamp.set_child(content)
        scroll.set_child(clamp)
        return scroll

    # -- página Sistema --------------------------------------------------------

    def _build_system_page(self) -> Gtk.Widget:
        content = _box(spacing=18)
        content.set_margin_top(22)
        content.set_margin_bottom(26)
        content.set_margin_start(24)
        content.set_margin_end(24)

        service_card = _box(spacing=10, css="card")
        service_card.append(_label(_("Servicio local"), css="section-title", xalign=0.0))
        self.sys_service_label = _label(_("Sin conexión"), wrap=True, xalign=0.0)
        service_card.append(self.sys_service_label)
        self.sys_service_error = _label("", css="error-text", wrap=True, xalign=0.0)
        self.sys_service_error.set_visible(False)
        service_card.append(self.sys_service_error)
        service_actions = _box(Gtk.Orientation.HORIZONTAL, 10)
        self.refresh_devices_button = Gtk.Button.new_with_label(_("Actualizar dispositivos"))
        self.refresh_devices_button.connect("clicked", self._on_refresh_devices)
        service_actions.append(self.refresh_devices_button)
        service_card.append(service_actions)
        content.append(service_card)

        virtual_card = _box(spacing=8, css="card")
        virtual_card.append(_label(_("Dispositivos virtuales de PipeWire"), css="section-title", xalign=0.0))
        virtual_card.append(
            _label(
                _("El puente los crea automáticamente al iniciar. Si reinicias PipeWire "
                "o desaparecen, se vuelven a crear solos."),
                css="muted",
                wrap=True,
                xalign=0.0,
            )
        )
        self.sys_virtual_call = _label(_("Seamless Driver Call: comprobando…"), xalign=0.0)
        self.sys_virtual_mic = _label(_("Seamless Driver Mic: comprobando…"), xalign=0.0)
        self.sys_virtual_error = _label("", css="error-text", wrap=True, xalign=0.0)
        self.sys_virtual_error.set_visible(False)
        virtual_card.append(self.sys_virtual_call)
        virtual_card.append(self.sys_virtual_mic)
        virtual_card.append(self.sys_virtual_error)
        virtual_card.append(
            _label(
                _("Nombres internos: seamless_driver_call (salida) y "
                "seamless_driver_mic_sink / seamless_driver_mic (micrófono)."),
                css="muted",
                wrap=True,
                xalign=0.0,
            )
        )
        content.append(virtual_card)

        local_card = _box(spacing=8, css="card")
        local_card.append(_label(_("Motores locales"), css="section-title", xalign=0.0))
        self.sys_local_label = _label(_("Comprobando…"), wrap=True, xalign=0.0)
        local_card.append(self.sys_local_label)
        local_card.append(
            _label(
                _("Todo se procesa en este equipo, sin conexión. Para añadir idiomas o "
                "motores, repite la instalación; por ejemplo: "
                "./install.sh --languages spa,eng,fra"),
                css="muted",
                wrap=True,
                xalign=0.0,
            )
        )
        content.append(local_card)

        physical_card = _box(spacing=8, css="card")
        physical_card.append(_label(_("Dispositivos físicos detectados"), css="section-title", xalign=0.0))
        physical_card.append(_label(_("Micrófonos"), css="muted", xalign=0.0))
        self.sys_mics_label = _label(_("Comprobando…"), wrap=True, xalign=0.0)
        physical_card.append(self.sys_mics_label)
        physical_card.append(_label(_("Salidas"), css="muted", xalign=0.0))
        self.sys_outputs_label = _label(_("Comprobando…"), wrap=True, xalign=0.0)
        physical_card.append(self.sys_outputs_label)
        content.append(physical_card)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        clamp = Adw.Clamp()
        clamp.set_maximum_size(900)
        clamp.set_tightening_threshold(700)
        clamp.set_child(content)
        scroll.set_child(clamp)
        return scroll

    # -- página Ajustes --------------------------------------------------------

    def _make_spin(
        self,
        title: str,
        subtitle: str,
        lower: float,
        upper: float,
        step: float,
        digits: int = 0,
    ) -> Adw.SpinRow:
        adjustment = Gtk.Adjustment(
            value=lower,
            lower=lower,
            upper=upper,
            step_increment=step,
            page_increment=step * 10,
            page_size=0,
        )
        row = Adw.SpinRow.new(adjustment, 0, digits)
        row.set_title(title)
        row.set_subtitle(subtitle)
        row.connect("notify::value", self._on_setting_changed)
        return row

    def _make_combo(self, title: str, subtitle: str, labels: list[str]) -> AutoComboRow:
        row = AutoComboRow()
        row.set_title(title)
        row.set_subtitle(subtitle)
        row.set_model(Gtk.StringList.new(labels))
        row.connect("notify::selected", self._on_setting_changed)
        return row

    def _build_engines_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup()
        group.set_title(_("Motores"))
        group.set_description(_(
            "Todos funcionan en este equipo. Si el elegido no admite un idioma, se usa otro que esté instalado."))
        self.engine_rows: dict[str, AutoComboRow] = {}
        self.hex_values = [""]
        self._hex_loading = False
        self._hex_loaded = False
        self.row_hex_model = self._make_combo(
            _("Modelo de Hex"), _("Solo se muestran los que ya has descargado en Hex."), [_("El elegido en Hex")])
        self.row_hex_model.set_visible(False)
        for layer, title in (("asr", _("Reconocimiento de voz")), ("mt", _("Traducción")), ("tts", _("Voz"))):
            row = self._make_combo(title, "", [engine.name for engine in ENGINES[layer].values()])
            row.connect("notify::selected", lambda *_args: self._render_choices())
            self.engine_rows[layer] = row
            group.add(row)
            if layer == "asr":
                group.add(self.row_hex_model)
        self.row_vocabulary = Adw.EntryRow()
        self.row_vocabulary.set_title(_("Vocabulario para Whisper (nombres y marcas, separados por comas)"))
        self.row_vocabulary.connect("changed", self._on_setting_changed)
        group.add(self.row_vocabulary)
        return group

    def _chosen_engine(self, layer: str) -> str:
        return list(ENGINES[layer])[self.engine_rows[layer].get_selected()]

    def _render_choices(self) -> None:
        """Explica el motor elegido y ofrece las voces de NeuTTS Mini de cada idioma."""
        installed = local.installed_engines()
        for layer, row in self.engine_rows.items():
            engine = self._chosen_engine(layer)
            about = _(ENGINES[layer][engine].about)
            row.set_subtitle(about if engine in installed else f"{about} {_('No está instalado.')}")
        if hasattr(self, "row_hex_model"):
            using_hex = self._chosen_engine("asr") == "hex"
            self.row_hex_model.set_visible(using_hex)
            if not using_hex:
                self._hex_loaded = False  # al volver a elegirlo se consulta otra vez
            elif "hex" in installed and not self._hex_loaded:
                self._load_hex_models()
        if not hasattr(self, "voice_rows"):
            return
        loading, self._loading = self._loading, True
        for side, row in self.voice_rows.items():
            language = self.row_lang_a if side == "a" else self.row_lang_b
            short = LANGUAGE_INFO[LANG_OPTIONS[language.get_selected()]].short
            current = self._chosen_voice(side)
            values = ["", *(voice for voice, spoken in NEUTTS_VOICES.items() if spoken == short)]
            self.voice_values[side] = values
            row.set_model(Gtk.StringList.new([_("Automática"), *(voice.capitalize() for voice in values[1:])]))
            row.set_selected(values.index(current) if current in values else 0)
            row.set_visible(self._chosen_engine("tts") == "neutts" and len(values) > 1)
        self._loading = loading

    def _fill_hex_models(self, models: list[dict[str, Any]], current: str) -> None:
        names = {str(model["id"]): str(model["name"]) for model in models}
        if current and current not in names:
            names[current] = _("{0} (no disponible)", current) if models else current
        self.hex_values = ["", *names]
        loading, self._loading = self._loading, True
        self.row_hex_model.set_model(Gtk.StringList.new([_("El elegido en Hex"), *names.values()]))
        self.row_hex_model.set_selected(self.hex_values.index(current))
        self._loading = loading

    def _chosen_hex_model(self) -> str:
        selected = self.row_hex_model.get_selected()
        return self.hex_values[selected] if 0 <= selected < len(self.hex_values) else ""

    def _load_hex_models(self) -> None:
        """Pide la lista al servicio; si Hex está cerrado tarda unos segundos."""
        if self._hex_loading or not self.daemon_connected:
            return
        self._hex_loading = self._hex_loaded = True

        def done(result: dict[str, Any]) -> None:
            self._hex_loading = False
            self.row_hex_model.set_subtitle(_("Solo se muestran los que ya has descargado en Hex."))
            self._fill_hex_models(result["models"], self._chosen_hex_model())

        def failed(exc: Exception) -> None:
            self._hex_loading = False
            self.row_hex_model.set_subtitle(notice(str(exc)))

        self._run_async(lambda: self.client.request("GET", "/api/hex/models", timeout=25.0), done, failed)

    def _chosen_voice(self, side: str) -> str:
        return self.voice_values[side][self.voice_rows[side].get_selected()]

    def _build_settings_page(self) -> Gtk.Widget:
        self._loading = True
        page = Adw.PreferencesPage()

        page.add(self._build_engines_group())

        # Idiomas y voces
        lang_group = Adw.PreferencesGroup()
        lang_group.set_title(_("Idiomas y voces"))
        lang_group.set_description(_(
            "El lado A eres tú y el lado B es la persona remota. "
            "Para añadir idiomas repite la instalación con --languages."))
        self.language_labels = [
            _lang_label(code) if code in READY_LANGUAGES or not READY_LANGUAGES
            else f"{_('{0} · no instalado', LANG_NAMES[code])} ({code})" for code in LANG_OPTIONS]
        self.row_lang_a = self._make_combo(_("Idioma del lado A (tú)"), "", self.language_labels)
        self.row_lang_b = self._make_combo(_("Idioma del lado B (persona remota)"), "", self.language_labels)
        self.voice_values = {"a": [""], "b": [""]}
        self.voice_rows = {
            "a": self._make_combo(_("Voz del lado A"), _("Lee lo que oyes tú."), [_("Automática")]),
            "b": self._make_combo(_("Voz del lado B"), _("Lee lo que oye la persona remota."), [_("Automática")]),
        }
        for row in (self.row_lang_a, self.row_lang_b):
            row.connect("notify::selected", lambda *_args: self._render_choices())
        self.row_improve = Adw.SwitchRow()
        self.row_improve.set_title(_("Mejorar lo que digo"))
        self.row_improve.set_subtitle(
            _("Con el mismo idioma en los dos lados, corrige errores y muletillas y reformula la frase antes de decirla. Solo en español e inglés.")
        )
        self.row_improve.connect("notify::active", self._on_setting_changed)
        self.row_voice_clone = Adw.SwitchRow()
        self.row_voice_clone.set_title(_("Usar mi voz al traducir hacia la llamada"))
        self.row_voice_clone.set_subtitle(
            _("NeuTTS Mini imita tu voz a partir de una grabación. Solo la oye la persona "
            "remota; si no es posible, se usa la voz normal."))
        self.row_voice_clone.connect("notify::active", self._on_setting_changed)
        self.row_voice_reference = Adw.ActionRow()
        self.row_voice_reference.set_title(_("Grabación de referencia"))
        self.row_voice_reference.set_subtitle(
            _("WAV de 3 a 20 segundos, mejor de 5 a 8, en tu idioma y sin ruido."))
        self.voice_reference_label = _label(_("Sin archivo"), css="muted")
        self.voice_reference_label.set_valign(Gtk.Align.CENTER)
        self.row_voice_reference.add_suffix(self.voice_reference_label)
        choose_voice = Gtk.Button.new_with_label(_("Elegir WAV…"))
        choose_voice.set_valign(Gtk.Align.CENTER)
        choose_voice.connect("clicked", self._on_choose_voice)
        self.row_voice_test = Adw.ActionRow()
        self.row_voice_test.set_title(_("Probar mi voz"))
        self.row_voice_test.set_subtitle(_("Oye el texto de tu grabación traducido, tal como lo oirá la otra persona."))
        self.voice_test_button = Gtk.Button.new_with_label(_("Escuchar"))
        self.voice_test_button.set_valign(Gtk.Align.CENTER)
        self.voice_test_button.connect("clicked", self._on_test_voice)
        self.row_voice_reference.add_suffix(choose_voice)
        self.row_voice_test.add_suffix(self.voice_test_button)
        self.row_voice_transcript = Adw.EntryRow()
        self.row_voice_transcript.set_title(_("Texto exacto de la grabación"))
        self.row_voice_transcript.connect("changed", self._on_setting_changed)
        self.row_openvoice = Adw.ActionRow()
        self.row_openvoice.set_title(_("Clonar textos con OpenVoice"))
        self.openvoice_button = Gtk.Button.new_with_label(_("Abrir"))
        self.openvoice_button.set_valign(Gtk.Align.CENTER)
        self.openvoice_button.connect("clicked", lambda *_args: self._show_tool("voice"))
        self.row_openvoice.add_suffix(self.openvoice_button)
        self._render_openvoice()
        for row in (self.row_lang_a, self.row_lang_b, *self.voice_rows.values(), self.row_improve, self.row_voice_clone,
                    self.row_voice_reference, self.row_voice_transcript, self.row_voice_test, self.row_openvoice):
            lang_group.add(row)
        page.add(lang_group)

        # Puente y VAD
        bridge_group = Adw.PreferencesGroup()
        bridge_group.set_title(_("Puente de audio y detección de voz"))
        bridge_group.set_description(
            _("Los cambios de dispositivos y VAD se aplican al reiniciar el puente.")
        )
        self.row_streaming = Adw.SwitchRow()
        self.row_streaming.set_title(_("Traducción por fragmentos"))
        self.row_streaming.set_subtitle(
            _("Procesar mientras continúa la conversación.")
        )
        self.row_streaming.connect("notify::active", self._on_setting_changed)
        self.row_simultaneous = Adw.SwitchRow()
        self.row_simultaneous.set_title(_("Modo simultáneo"))
        self.row_simultaneous.set_subtitle(
            _("Traduce mientras se habla, sin esperar al final de la frase. Usa bastante más procesador y necesita Parakeet.")
        )
        self.row_simultaneous.connect("notify::active", self._on_setting_changed)
        self.row_stream_chunk = self._make_spin(
            _("Duración máxima del fragmento"),
            _("Milisegundos. Fragmentos cortos responden antes, pero pierden contexto."),
            1500, 10000, 500,
        )
        self.row_stream_silence = self._make_spin(
            _("Pausa entre fragmentos"),
            _("Milisegundos de silencio para enviar antes del máximo."), 200, 1000, 50,
        )
        for row in (self.row_streaming, self.row_simultaneous, self.row_stream_chunk, self.row_stream_silence):
            bridge_group.add(row)
        self.row_overlap = AutoComboRow()
        self.row_overlap.set_title(_("Si habláis a la vez"))
        self.row_overlap.set_subtitle(_("Qué hacer con la traducción del interlocutor."))
        self.row_overlap.set_model(Gtk.StringList.new([
            _("Esperar a que termines"), _("Sonar a la vez"), _("Interrumpirla (se pierde)"),
        ]))
        self.row_overlap.connect("notify::selected", self._on_setting_changed)
        self.row_mic = AutoComboRow()
        self.row_mic.set_title(_("Micrófono físico"))
        self.row_mic.set_model(Gtk.StringList.new([_("Predeterminado del sistema")]))
        self.row_mic.connect("notify::selected", self._on_setting_changed)
        self.row_output = AutoComboRow()
        self.row_output.set_title(_("Auriculares o altavoz de salida"))
        self.row_output.set_model(Gtk.StringList.new([_("Predeterminado del sistema")]))
        self.row_output.connect("notify::selected", self._on_setting_changed)
        self._mic_values: list[str] = [""]
        self._output_values: list[str] = [""]
        self.row_vad = self._make_spin(
            _("Umbral VAD del micrófono"),
            _("RMS mínimo para detectar tu voz (0,001–0,5)."),
            0.001,
            0.5,
            0.002,
            3,
        )
        self.row_remote_vad = self._make_spin(
            _("Umbral VAD de la llamada"),
            _("RMS mínimo para detectar la voz remota (0,001–0,5)."),
            0.001,
            0.5,
            0.002,
            3,
        )
        self.row_silence = self._make_spin(
            _("Silencio para cerrar frase"),
            _("Milisegundos de silencio antes de enviar el turno."),
            200,
            5000,
            50,
        )
        self.row_min_utterance = self._make_spin(
            _("Duración mínima de voz"),
            _("Milisegundos mínimos para considerar una frase."),
            100,
            3000,
            50,
        )
        self.row_max_utterance = self._make_spin(
            _("Duración máxima por turno"),
            _("Corta frases muy largas y las envía a traducir."),
            1000,
            30000,
            500,
        )
        self.row_subtitles = Adw.SwitchRow()
        self.row_subtitles.set_title(_("Generar subtítulos"))
        self.row_subtitles.set_subtitle(_("Mostrar el texto original y traducido de cada turno."))
        self.row_subtitles.connect("notify::active", self._on_setting_changed)
        self.row_auto_turn = Adw.SwitchRow()
        self.row_auto_turn.set_title(_("Turnos automáticos"))
        self.row_auto_turn.set_subtitle(_("Alternar el turno activo tras cada respuesta."))
        self.row_auto_turn.connect("notify::active", self._on_setting_changed)
        for row in (
            self.row_overlap,
            self.row_mic,
            self.row_output,
            self.row_vad,
            self.row_remote_vad,
            self.row_silence,
            self.row_min_utterance,
            self.row_max_utterance,
            self.row_subtitles,
            self.row_auto_turn,
        ):
            bridge_group.add(row)
        page.add(bridge_group)

        # Estado de guardado
        ui_group = Adw.PreferencesGroup()
        ui_group.set_title(_("Interfaz"))
        ui_group.set_description(_("Idioma de los menús y textos."))
        self.row_ui_language = AutoComboRow()
        self.row_ui_language.set_title(_("Idioma de la interfaz"))
        self.row_ui_language.set_model(Gtk.StringList.new(
            [_("Automático (sistema)"), "Español", "English"]))
        self.row_ui_language.connect("notify::selected", self._on_setting_changed)
        ui_group.add(self.row_ui_language)
        page.add(ui_group)

        status_group = Adw.PreferencesGroup()
        status_group.set_title(_("Guardado"))
        status_group.set_description(
            _("Los ajustes se guardan automáticamente en "
            "~/.config/seamless-driver/config.json.")
        )
        status_row = Adw.ActionRow()
        status_row.set_title(_("Estado"))
        status_row.set_activatable(False)
        self.save_status_label = _label(_("Listo"), css="muted")
        self.save_status_label.set_valign(Gtk.Align.CENTER)
        status_row.add_suffix(self.save_status_label)
        status_group.add(status_row)
        page.add(status_group)

        self._render_choices()
        self._loading = False
        return page

    # -- ventana flotante de subtítulos ---------------------------------------

    def _build_float_window(self) -> None:
        window = Gtk.Window(application=self)
        window.set_title(_("Subtítulos — Seamless Driver"))
        window.set_default_size(780, 190)
        window.set_size_request(420, 120)
        window.set_resizable(True)
        window.set_hide_on_close(True)
        window.connect("close-request", self._on_float_close_request)

        surface = _box(spacing=6, css="floating-surface")
        head = _box(spacing=8, orientation=Gtk.Orientation.HORIZONTAL)
        self.float_meta = _label(_("Subtítulos en vivo"), css="floating-meta", xalign=0.0)
        self.float_meta.set_hexpand(True)
        self.float_state = _label("", css="floating-state")
        head.append(self.float_meta)
        head.append(self.float_state)
        # Las líneas se apoyan abajo; lo antiguo sale por arriba.
        lines = _box(spacing=2)
        lines.set_valign(Gtk.Align.END)
        self.float_previous = _label("", css="floating-previous", wrap=True, xalign=0.0)
        self.float_translation = _label(
            _("Esperando voz…"), css="floating-translation", wrap=True, xalign=0.0)
        lines.append(self.float_previous)
        lines.append(self.float_translation)
        clip = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                  vscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        clip.set_child(lines)
        adjustment = clip.get_vadjustment()
        adjustment.connect("changed", lambda a: a.set_value(a.get_upper() - a.get_page_size()))
        self.float_source = _label("", css="floating-source", wrap=True, xalign=0.0)
        surface.append(head)
        surface.append(clip)
        surface.append(self.float_source)
        window.set_child(surface)
        self.float_window = window

    # -- hilos de red ----------------------------------------------------------

    def _daemon_unit_path(self) -> Path:
        config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        return config_home / "systemd" / "user" / "seamless-driver-daemon.service"

    def _maybe_start_daemon(self) -> None:
        with self._daemon_lock:
            if self._spawned_proc is not None and self._spawned_proc.poll() is None:
                return
            unit = self._daemon_unit_path()
            if unit.exists() and shutil.which("systemctl"):
                try:
                    completed = subprocess.run(
                        ["systemctl", "--user", "start", "seamless-driver-daemon.service"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=4,
                        check=False,
                    )
                    if completed.returncode == 0:
                        return
                except (OSError, subprocess.SubprocessError):
                    pass
            state_home = Path(
                os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")
            )
            log_dir = state_home / "seamless-driver"
            try:
                log_dir.mkdir(parents=True, exist_ok=True)
                log_path = log_dir / "daemon.log"
                cmd = [
                    sys.executable,
                    str(PACKAGE / "web" / "daemon.py"),
                    "--port",
                    str(DAEMON_PORT),
                ]
                env = dict(os.environ)
                env["PYTHONUNBUFFERED"] = "1"
                with open(log_path, "ab") as log:
                    self._spawned_proc = subprocess.Popen(
                        cmd,
                        cwd=str(ROOT),
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=log,
                        start_new_session=True,
                        env=env,
                    )
            except OSError as exc:
                print(f"[seamless-driver] no se pudo iniciar el daemon: {exc}", file=sys.stderr)

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            now = time.monotonic()
            if now >= self._next_daemon_attempt:
                self._maybe_start_daemon()
                self._next_daemon_attempt = now + 2.0
            try:
                state = self.client.request("GET", "/api/state", timeout=1.3)
                GLib.idle_add(self._apply_state, state)
            except DaemonRequestError as exc:
                GLib.idle_add(self._apply_offline, str(exc))
            self._stop_event.wait(0.4)

    # -- acciones --------------------------------------------------------------

    def _run_async(
        self,
        fn: Callable[[], Any],
        on_success: Callable[[Any], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        def worker() -> None:
            try:
                result = fn()
            except Exception as exc:  # noqa: BLE001 - se muestra en la UI
                GLib.idle_add(lambda error=exc: (on_error(error), False)[1])
            else:
                GLib.idle_add(lambda value=result: (on_success(value), False)[1])

        threading.Thread(target=worker, daemon=True).start()

    def _on_bridge_clicked(self, *_args: Any) -> None:
        if self._bridge_pending or not self.daemon_connected:
            return
        running = bool((self._last_bridge or {}).get("running"))
        action = "stop" if running else "start"
        self._bridge_pending = True
        self._update_bridge_button(running)

        def success(snapshot: dict[str, Any]) -> None:
            self._bridge_pending = False
            if isinstance(snapshot, dict) and "bridge" in snapshot:
                self._apply_state(snapshot)
            self._toast(_("Puente detenido") if action == "stop" else _("Puente iniciado"))

        def error(exc: Exception) -> None:
            self._bridge_pending = False
            self._update_bridge_button(running)
            self._toast(_("No se pudo detener el puente: {0}" if action == "stop" else "No se pudo iniciar el puente: {0}", exc), 5)

        self._run_async(
            lambda: self.client.request(
                "POST", f"/api/bridge/{action}", timeout=30.0
            ),
            success,
            error,
        )

    def _on_mute_clicked(self, *_args: Any) -> None:
        action = "unmute" if (self._last_bridge or {}).get("muted") else "mute"
        self._run_async(
            lambda: self.client.request("POST", f"/api/bridge/{action}"),
            self._apply_state,
            lambda exc: self._toast(_("No se pudo cambiar el micrófono: {0}", exc), 5),
        )

    def _update_mute_button(self, muted: bool) -> None:
        self._set_button(
            self.mute_button, _("Encender micrófono") if muted else _("Apagar micrófono"),
            "microphone-disabled-symbolic" if muted else "microphone-sensitivity-high-symbolic")
        self.mute_button.set_sensitive(self.daemon_connected)
        if muted:
            self.mute_button.add_css_class("destructive-action")
        else:
            self.mute_button.remove_css_class("destructive-action")

    def _on_clear_turns(self, *_args: Any) -> None:
        if not self.daemon_connected:
            return

        def success(_result: Any) -> None:
            self._toast(_("Historial borrado"))
            self._last_turns_sig = None

        def error(exc: Exception) -> None:
            self._toast(_('No se pudo limpiar el historial: {0}', exc), 4)

        self._run_async(
            lambda: self.client.request("POST", "/api/turns/clear", timeout=3.0),
            success,
            error,
        )

    def _on_refresh_devices(self, *_args: Any) -> None:
        if not self.daemon_connected:
            return

        def success(result: dict[str, Any]) -> None:
            self._toast(_("Dispositivos actualizados"))
            if isinstance(result, dict) and "virtual" in result:
                self.virtual = result.get("virtual", {})
                self._render_virtual_status()
                self._render_status_pill()

        def error(exc: Exception) -> None:
            self._toast(_('No se pudieron actualizar los dispositivos: {0}', exc), 4)

        self._run_async(
            lambda: self.client.request("POST", "/api/devices/refresh", timeout=8.0),
            success,
            error,
        )

    def _on_float_switch(self, row: Adw.SwitchRow, _pspec: Any) -> None:
        if self._loading_float:
            return
        self._float_enabled = bool(row.get_active())
        if self._float_enabled:
            self._float_dismissed = False
        self._update_float_visibility()

    def _on_float_close_request(self, *_args: Any) -> bool:
        self._float_enabled = False
        self._float_dismissed = True
        self._loading_float = True
        self.float_switch.set_active(False)
        self._loading_float = False
        if self.float_window is not None:
            self.float_window.hide()
        self._float_visible = False
        return True

    # -- configuración ---------------------------------------------------------

    def _load_config_into_ui(self, cfg: dict[str, Any]) -> None:
        if not self.window:
            return
        self._loading = True
        try:
            for layer, row in self.engine_rows.items():
                row.set_selected(list(ENGINES[layer]).index(cfg[f"{layer}_engine"]))
            hex_model = str(cfg.get("hex_model") or "")
            if hex_model in self.hex_values:
                self.row_hex_model.set_selected(self.hex_values.index(hex_model))
            else:
                self._fill_hex_models([], hex_model)
                self._hex_loaded = False
            self._render_choices()
            self.row_vocabulary.set_text(str(cfg.get("vocabulary") or ""))
            for row, code in (
                (self.row_lang_a, str(cfg.get("language_a") or "spa")),
                (self.row_lang_b, str(cfg.get("language_b") or "eng")),
            ):
                try:
                    index = LANG_OPTIONS.index(code)
                except ValueError:
                    index = 0
                row.set_selected(index)
            for side, row in self.voice_rows.items():
                voice = str(cfg.get(f"voice_{side}") or "")
                values = self.voice_values[side]
                row.set_selected(values.index(voice) if voice in values else 0)
            self.row_ui_language.set_selected(
                UI_LANGUAGES.index(cfg.get("ui_language", "auto")))
            self.row_vad.set_value(float(cfg.get("vad_threshold", 0.018)))
            self.row_remote_vad.set_value(
                float(cfg.get("remote_vad_threshold", 0.012))
            )
            self.row_silence.set_value(int(cfg.get("silence_ms", 700)))
            self.row_streaming.set_active(bool(cfg.get("streaming", True)))
            self.row_simultaneous.set_active(bool(cfg.get("simultaneous", False)))
            self.row_overlap.set_selected(
                OVERLAP_OPTIONS.index(cfg.get("overlap", "wait"))
            )
            self.row_stream_chunk.set_value(int(cfg.get("stream_chunk_ms", 4000)))
            self.row_stream_silence.set_value(int(cfg.get("stream_silence_ms", 400)))
            self.row_improve.set_active(bool(cfg.get("improve", False)))
            self.row_voice_clone.set_active(bool(cfg.get("voice_clone", False)))
            self._render_openvoice()
            self._voice_reference = str(cfg.get("voice_reference") or "")
            self.voice_reference_label.set_text(
                Path(self._voice_reference).name if self._voice_reference else _("Sin archivo")
            )
            self.row_voice_transcript.set_text(str(cfg.get("voice_transcript") or ""))
            self.row_min_utterance.set_value(int(cfg.get("min_utterance_ms", 350)))
            self.row_max_utterance.set_value(int(cfg.get("max_utterance_ms", 12000)))
            self.row_subtitles.set_active(bool(cfg.get("subtitles", True)))
            self.row_auto_turn.set_active(bool(cfg.get("auto_turn", True)))
            self._rebuild_device_row(
                self.row_mic,
                "_mic_values",
                self.last_devices.get("microphones", []),
                str(cfg.get("physical_mic") or ""),
            )
            self._rebuild_device_row(
                self.row_output,
                "_output_values",
                self.last_devices.get("outputs", []),
                str(cfg.get("physical_output") or ""),
            )
        finally:
            self._loading = False
        self._set_save_status(_("Listo"))

    @staticmethod
    def _select_device(row: AutoComboRow, values: list[str], current: str) -> None:
        try:
            index = values.index(current)
        except ValueError:
            index = 0
        row.set_selected(index)

    def _on_choose_voice(self, *_args: Any) -> None:
        from seamless_driver.desktop.tools import call

        dialog = Gtk.FileDialog(title=_("Elegir grabación de tu voz"))
        wav_filter = Gtk.FileFilter()
        wav_filter.set_name(_("Audio WAV"))
        wav_filter.add_mime_type("audio/wav")
        wav_filter.add_pattern("*.wav")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(wav_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(wav_filter)

        def chosen(source: Gtk.FileDialog, result: Any) -> None:
            try:
                selected = source.open_finish(result)
            except GLib.Error:
                return
            path = selected.get_path() if selected is not None else None
            if not path:
                return

            def saved(reply: tuple[bytes, dict]) -> None:
                data = json.loads(reply[0])
                self._voice_reference = data["path"]
                self.voice_reference_label.set_text(Path(data["path"]).name)
                self.row_voice_transcript.set_text(data["transcript"])
                self._schedule_save()

            # El servicio la comprueba, la copia y propone el texto.
            self._run_async(
                lambda: call(self.client.base_url, "/api/voice-reference", Path(path).read_bytes(), "audio/wav"),
                saved, lambda exc: self._toast(str(exc)))

        dialog.open(self.window, None, chosen)

    def _on_test_voice(self, *_args: Any) -> None:
        """Dice en el idioma remoto, con tu voz, el texto de la grabación."""
        from seamless_driver.desktop.tools import call, temp_wav

        self.voice_test_button.set_sensitive(False)
        self._toast(_("Preparando tu voz…"))

        def work() -> str:
            return temp_wav(call(self.client.base_url, "/api/voice-test", b"", "application/json")[0])

        def play(path: str) -> None:
            self.voice_test_button.set_sensitive(True)
            stream = Gtk.MediaFile.new_for_filename(path)
            stream.connect("notify::ended", lambda *_a: Path(path).unlink(missing_ok=True))
            self._voice_test = stream  # sin referencia, dejaría de sonar
            stream.play()

        def failed(exc: Exception) -> None:
            self.voice_test_button.set_sensitive(True)
            self._toast(str(exc), 6)

        self._run_async(work, play, failed)

    def _on_setting_changed(self, *_args: Any) -> None:
        if self._loading or self._loading_devices:
            return
        self._schedule_save()

    def _schedule_save(self, delay_ms: int = 450) -> None:
        if self._save_timeout_id:
            GLib.source_remove(self._save_timeout_id)
        self._save_timeout_id = GLib.timeout_add(delay_ms, self._save_config_debounced)
        self._set_save_status(_("Guardando…"))

    def _collect_config(self) -> dict[str, Any]:
        cfg = dict(self.config)
        for layer in ENGINES:
            cfg[f"{layer}_engine"] = self._chosen_engine(layer)
        cfg["hex_model"] = self._chosen_hex_model()
        cfg["vocabulary"] = self.row_vocabulary.get_text().strip()
        selected_a = self.row_lang_a.get_selected()
        selected_b = self.row_lang_b.get_selected()
        if 0 <= selected_a < len(LANG_OPTIONS):
            cfg["language_a"] = LANG_OPTIONS[selected_a]
        if 0 <= selected_b < len(LANG_OPTIONS):
            cfg["language_b"] = LANG_OPTIONS[selected_b]
        for side in ("a", "b"):
            cfg[f"voice_{side}"] = self._chosen_voice(side)
        cfg["ui_language"] = UI_LANGUAGES[self.row_ui_language.get_selected()]
        cfg["subtitles"] = bool(self.row_subtitles.get_active())
        cfg["auto_turn"] = bool(self.row_auto_turn.get_active())
        cfg["vad_threshold"] = round(float(self.row_vad.get_value()), 4)
        cfg["remote_vad_threshold"] = round(
            float(self.row_remote_vad.get_value()), 4
        )
        cfg["silence_ms"] = int(round(self.row_silence.get_value()))
        cfg["streaming"] = bool(self.row_streaming.get_active())
        cfg["simultaneous"] = bool(self.row_simultaneous.get_active())
        cfg["overlap"] = OVERLAP_OPTIONS[min(self.row_overlap.get_selected(), 2)]
        cfg["stream_chunk_ms"] = int(round(self.row_stream_chunk.get_value()))
        cfg["stream_silence_ms"] = int(round(self.row_stream_silence.get_value()))
        cfg["improve"] = bool(self.row_improve.get_active())
        cfg["voice_clone"] = bool(self.row_voice_clone.get_active())
        cfg["voice_reference"] = getattr(self, "_voice_reference", "")
        cfg["voice_transcript"] = self.row_voice_transcript.get_text().strip()
        cfg["min_utterance_ms"] = int(round(self.row_min_utterance.get_value()))
        cfg["max_utterance_ms"] = int(round(self.row_max_utterance.get_value()))
        mic_index = self.row_mic.get_selected()
        cfg["physical_mic"] = (
            self._mic_values[mic_index]
            if 0 <= mic_index < len(self._mic_values)
            else ""
        )
        output_index = self.row_output.get_selected()
        cfg["physical_output"] = (
            self._output_values[output_index]
            if 0 <= output_index < len(self._output_values)
            else ""
        )
        return cfg

    def _save_config_debounced(self) -> bool:
        self._save_timeout_id = 0
        if not self.daemon_connected:
            self._set_save_status(_("Sin conexión con el servicio"), error=True)
            return False
        if self._save_inflight:
            self._pending_save_again = True
            return False
        payload = self._collect_config()
        self._save_inflight = True
        self._set_save_status(_("Guardando…"))

        def success(result: dict[str, Any]) -> None:
            self._save_inflight = False
            updated = result.get("config")
            if isinstance(updated, dict):
                self.config = dict(updated)
            if i18n.resolve(str(self.config.get("ui_language", "auto"))) != i18n.current():
                # Los textos se fijan al construir la ventana: se reabre en el nuevo idioma.
                self.restart_requested = True
                self.quit()
                return
            self._set_save_status(_("Guardado"))
            if self.state is not None:
                self._render_bridge(self._last_bridge, self.config)
                self._render_config_dependent()
            if self._pending_save_again:
                self._pending_save_again = False
                self._schedule_save(60)

        def error(exc: Exception) -> None:
            self._save_inflight = False
            self._pending_save_again = False
            self._set_save_status(_("Error al guardar"), error=True)
            self._toast(_('No se pudieron guardar los ajustes: {0}', exc), 5)

        self._run_async(
            lambda: self.client.request(
                "PUT", "/api/config", payload, timeout=5.0
            ),
            success,
            error,
        )
        return False

    # -- refresco de dispositivos ---------------------------------------------

    def _refresh_device_models(
        self,
        devices: dict[str, list[dict[str, str]]],
    ) -> None:
        if not self.window:
            return
        signature = (
            tuple(
                (item.get("name", ""), item.get("description", ""))
                for item in devices.get("microphones", [])
            ),
            tuple(
                (item.get("name", ""), item.get("description", ""))
                for item in devices.get("outputs", [])
            ),
        )
        if signature == self.devices_signature:
            return
        self.devices_signature = signature
        self.last_devices = devices
        self._rebuild_device_row(
            self.row_mic,
            "_mic_values",
            devices.get("microphones", []),
            self._current_device_value(self.row_mic, self._mic_values),
        )
        self._rebuild_device_row(
            self.row_output,
            "_output_values",
            devices.get("outputs", []),
            self._current_device_value(self.row_output, self._output_values),
        )

    @staticmethod
    def _current_device_value(row: AutoComboRow, values: list[str]) -> str:
        index = row.get_selected()
        if 0 <= index < len(values):
            return values[index]
        return ""

    def _rebuild_device_row(
        self,
        row: AutoComboRow,
        attr_name: str,
        devices: list[dict[str, str]],
        current: str,
    ) -> None:
        self._loading_devices = True
        try:
            labels: list[str] = [_("Predeterminado del sistema")]
            values: list[str] = [""]
            seen: dict[str, int] = {}
            for item in devices:
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                description = (
                    str(item.get("description") or name).replace("\u00a0", " ").strip()
                )
                seen[description] = seen.get(description, 0) + 1
                labels.append(description)
                values.append(name)
            # Desambigua descripciones repetidas añadiendo el nombre interno.
            counts: dict[str, int] = {}
            for index in range(1, len(labels)):
                counts[labels[index]] = counts.get(labels[index], 0) + 1
            for index in range(1, len(labels)):
                if counts[labels[index]] > 1:
                    labels[index] = f"{labels[index]} — {values[index]}"
            if current and current not in values:
                labels.append(_('{0} (no disponible)', current))
                values.append(current)
            setattr(self, attr_name, values)
            row.set_model(Gtk.StringList.new(labels))
            try:
                selected = values.index(current)
            except ValueError:
                selected = 0
            row.set_selected(selected)
        finally:
            self._loading_devices = False

    # -- aplicación del estado -------------------------------------------------

    def _apply_state(self, state: dict[str, Any]) -> bool:
        if not isinstance(state, dict) or "bridge" not in state:
            return False
        self.state = state
        self.daemon_connected = True
        self.daemon_error = ""
        self._last_bridge = state.get("bridge") or {}
        self.virtual = state.get("virtual") or {}
        devices = state.get("devices") or {"microphones": [], "outputs": []}
        cfg_from_daemon = state.get("config") or {}

        self._refresh_device_models(devices)
        if not self.config_loaded and cfg_from_daemon:
            self.config = dict(cfg_from_daemon)
            self._load_config_into_ui(self.config)
            self.config_loaded = True
        elif self.config_loaded:
            # Mantiene solo las claves de configuración que no edita la UI.
            for key in ("input_device", "output_device"):
                if key in cfg_from_daemon:
                    self.config[key] = cfg_from_daemon[key]

        self._render_daemon_info(state)
        self._render_local_status()
        self._render_bridge(self._last_bridge, self.config)
        self._render_system_devices(devices)
        self._render_virtual_status()
        self._render_status_pill()
        return False

    def _apply_offline(self, message: str) -> bool:
        self.daemon_connected = False
        self.daemon_error = message
        if self.window is None:
            return False
        self._set_pill(self.header_pill, _("Servicio sin conexión"), "error")
        self.hero_title.set_text(_("Servicio no disponible"))
        self.hero_desc.set_text(
            _("Iniciando o reconectando con el servicio local de Seamless Driver…")
        )
        self.hero_api_label.set_text(_("Motores locales: sin comprobar"))
        self.hero_error_label.set_text("")
        self.hero_error_label.set_visible(False)
        self._set_button(self.bridge_button, _("Iniciar puente"), "media-playback-start-symbolic")
        self.bridge_button.set_sensitive(False)
        for cls in ("suggested-action", "destructive-action"):
            self.bridge_button.remove_css_class(cls)
        self.bridge_button.add_css_class("suggested-action")
        self._update_mute_button(False)
        self.voice_note.set_text("")
        for side in ("a", "b"):
            widgets = self.side_widgets[side]
            self._set_pill(widgets["state"], _("Sin conexión"), "error")
            widgets["level"].set_fraction(0.0)
            widgets["latency"].set_text(_("Sin respuestas todavía"))
            widgets["error"].set_visible(False)
        if self.sys_service_label is not None:
            self.sys_service_label.set_text(
                _("No se puede conectar con el servicio local. Se reintentará "
                "automáticamente.")
            )
            self.sys_service_error.set_text(message)
            self.sys_service_error.set_visible(True)
            self.sys_virtual_call.set_text(_("Seamless Driver Call: sin conexión"))
            self.sys_virtual_mic.set_text(_("Seamless Driver Mic: sin conexión"))
            self.sys_mics_label.set_text(_("Sin conexión"))
            self.sys_outputs_label.set_text(_("Sin conexión"))
            if self.sys_local_label is not None:
                self.sys_local_label.set_text(_("Sin conexión con el servicio local"))
            self.refresh_devices_button.set_sensitive(False)
        if self.float_window is not None and self._float_visible:
            self.float_window.hide()
            self._float_visible = False
        return False

    # -- renderizado -----------------------------------------------------------

    def _render_status_pill(self) -> None:
        if not self.daemon_connected:
            self._set_pill(self.header_pill, _("Servicio sin conexión"), "error")
            return
        bridge = self._last_bridge or {}
        if bridge.get("running"):
            self._set_pill(self.header_pill, _("Puente activo"), "ok")
            return
        if not self.virtual.get("ready"):
            self._set_pill(self.header_pill, _("Dispositivos pendientes"), "warn")
            return
        if not ((self.state or {}).get("local") or {}).get("available"):
            self._set_pill(self.header_pill, _("Faltan modelos"), "warn")
            return
        self._set_pill(self.header_pill, _("Listo"), "ok")

    def _update_bridge_button(self, running: bool) -> None:
        if self._bridge_pending:
            self.bridge_button.set_label(_("Deteniendo…") if running else _("Iniciando…"))
            self.bridge_button.set_sensitive(False)
            return
        self._set_button(
            self.bridge_button, _("Detener puente") if running else _("Iniciar puente"),
            "media-playback-stop-symbolic" if running else "media-playback-start-symbolic")
        self.bridge_button.set_sensitive(self.daemon_connected)
        self.bridge_button.remove_css_class("suggested-action")
        self.bridge_button.remove_css_class("destructive-action")
        self.bridge_button.add_css_class(
            "destructive-action" if running else "suggested-action"
        )

    def _render_bridge(self, bridge: dict[str, Any], cfg: dict[str, Any]) -> None:
        if self.window is None:
            return
        running = bool(bridge.get("running"))
        bridge_error = str(bridge.get("error") or "")
        self.hero_title.set_text(_("Llamada en curso") if running else _("Puente detenido"))
        self.hero_desc.set_text(
            _("El puente está traduciendo en ambos sentidos. Usa los dispositivos "
            "virtuales en tu app de llamadas; puedes minimizar esta ventana.")
            if running
            else _("Inicia el puente para traducir tu voz y la de la persona remota.")
        )
        self._update_bridge_button(running)
        muted = bool(bridge.get("muted"))
        self._update_mute_button(muted)
        if bridge_error:
            self.hero_error_label.set_text(bridge_error)
            self.hero_error_label.set_visible(True)
        else:
            self.hero_error_label.set_text("")
            self.hero_error_label.set_visible(False)

        sides = bridge.get("sides") or {}
        levels = bridge.get("levels") or {}
        for side in ("a", "b"):
            widgets = self.side_widgets[side]
            info = sides.get(side) or {}
            side_state = str(info.get("state") or "idle") if running else "idle"
            label = STATE_LABELS.get(side_state, side_state)
            kind = {
                "speaking": "ok",
                "processing": "warn",
                "capturing": "accent",
                "listening": "idle",
                "idle": "idle",
            }.get(side_state, "idle")
            if side == "a" and muted and side_state in ("idle", "listening"):
                label, kind = _("Micrófono apagado"), "error"
            self._set_pill(widgets["state"], label, kind)
            level = 0.0
            if running:
                try:
                    level = float(levels.get(side, 0.0) or 0.0)
                except (TypeError, ValueError):
                    level = 0.0
            widgets["level"].set_fraction(max(0.0, min(1.0, level)))
            try:
                latency_ms = info.get("latency_ms")
            except AttributeError:
                latency_ms = None
            widgets["latency"].set_text(_format_latency(latency_ms))
            side_error = str(info.get("error") or "")
            widgets["error"].set_text(side_error)
            widgets["error"].set_visible(bool(side_error))
        voice = ((self.state or {}).get("local") or {}).get("voice") or {}
        problem = str(voice.get("problem") or "")
        self.voice_note.set_text(
            _("No se usa tu voz: {0}", notice(problem)) if problem
            else _("La persona remota oye tu voz imitada.") if voice.get("enabled")
            else _("La persona remota oye una voz estándar. Para que oiga la tuya, actívala en Ajustes → Idiomas y voces."))
        self._render_config_dependent()

        turns = bridge.get("turns") or []
        if not isinstance(turns, list):
            turns = []
        self._turns = turns
        self.clear_turns_button.set_sensitive(bool(turns) and self.daemon_connected)
        self._render_turns(turns, cfg)
        self._render_subtitles(turns, running and bool(cfg.get("subtitles", True)))
        self._update_float_visibility()

    def _render_config_dependent(self) -> None:
        if self.window is None:
            return
        cfg = self.config
        lang_a = str(cfg.get("language_a") or "spa")
        lang_b = str(cfg.get("language_b") or "eng")
        if hasattr(self, "side_widgets"):
            self.side_widgets["a"]["lang"].set_text(
                f"{_lang_label(lang_a)} → {_lang_label(lang_b)}"
            )
            self.side_widgets["b"]["lang"].set_text(
                f"{_lang_label(lang_b)} → {_lang_label(lang_a)}"
            )
        mic = str(cfg.get("physical_mic") or "")
        output = str(cfg.get("physical_output") or "")
        mic_text = self._device_description(self.last_devices.get("microphones", []), mic)
        output_text = self._device_description(
            self.last_devices.get("outputs", []), output
        )
        if hasattr(self, "physical_summary_label"):
            self.physical_summary_label.set_text(
                _('Dispositivos físicos: micrófono {0} · salida {1}.', mic_text, output_text)
            )

    @staticmethod
    def _device_description(
        devices: list[dict[str, str]], name: str
    ) -> str:
        if not name:
            return _("predeterminado del sistema")
        for item in devices:
            if item.get("name") == name:
                return str(item.get("description") or name)
        return _('{0} (no disponible)', name)

    def _render_daemon_info(self, state: dict[str, Any]) -> None:
        daemon = state.get("daemon") or {}
        if self.sys_service_label is None:
            return
        uptime = 0.0
        try:
            uptime = time.time() - float(daemon.get("started_at") or time.time())
        except (TypeError, ValueError):
            pass
        self.sys_service_label.set_text(
            _('Servicio local activo · versión {0} · PID {1} · puerto {2} · en marcha desde hace {3}.', daemon.get('version', '?'), daemon.get('pid', '?'), daemon.get('port', '?'), _format_duration(uptime))
        )
        self.sys_service_error.set_text("")
        self.sys_service_error.set_visible(False)
        self.refresh_devices_button.set_sensitive(True)

    def _render_local_status(self) -> None:
        if not self.window or self.sys_local_label is None:
            return
        local = (self.state or {}).get("local")
        if not isinstance(local, dict):
            self.sys_local_label.set_text(_("Estado no disponible"))
            return
        available = bool(local.get("available"))
        engines = " / ".join(dict.fromkeys(local["active"].values()))
        names = [engine.name for layer in ENGINES.values() for key, engine in layer.items()
                 if key in local["installed"]]
        lines = [_("En uso: {0}", engines) if available else str(local["message"])]
        if names:
            lines.append(_("Motores instalados: {0}", ", ".join(names)))
        if local["languages"]:
            lines.append(_("Idiomas instalados: {0}", ", ".join(sorted(LANG_NAMES[code] for code in local["languages"]))))
        self.sys_local_label.set_text("\n".join(lines))
        self.hero_api_label.set_text(_("Sin conexión: {0}", engines) if available else str(local["message"]))
        for widget in (self.sys_local_label, self.hero_api_label):
            (widget.remove_css_class if available else widget.add_css_class)("error-text")

    def _render_virtual_status(self) -> None:
        if not self.window:
            return
        virtual = self.virtual or {}
        ready = bool(virtual.get("ready"))
        call_ok = bool(virtual.get("call_sink"))
        mic_ok = bool(virtual.get("mic_sink") and virtual.get("mic_source"))
        self.sys_virtual_call.set_text(
            f"Seamless Driver Call: {_('disponible') if call_ok else _('no disponible')}"
        )
        self.sys_virtual_mic.set_text(
            f"Seamless Driver Mic: {_('disponible') if mic_ok else _('no disponible')}"
        )
        error = str(virtual.get("error") or "")
        self.sys_virtual_error.set_text(error)
        self.sys_virtual_error.set_visible(bool(error))
        if not self.daemon_connected:
            self.sys_virtual_call.set_text(_("Seamless Driver Call: sin conexión"))
            self.sys_virtual_mic.set_text(_("Seamless Driver Mic: sin conexión"))
        elif ready:
            pass

    def _render_system_devices(self, devices: dict[str, list[dict[str, str]]]) -> None:
        if not self.window:
            return
        mics = devices.get("microphones", [])
        outputs = devices.get("outputs", [])
        if mics:
            self.sys_mics_label.set_text(
                "\n".join(
                    f"• {str(item.get('description') or item.get('name')).replace(chr(0xA0), ' ')} "
                    f"({item.get('name')})"
                    for item in mics
                )
            )
        else:
            self.sys_mics_label.set_text(_("No se detectaron micrófonos físicos."))
        if outputs:
            self.sys_outputs_label.set_text(
                "\n".join(
                    f"• {str(item.get('description') or item.get('name')).replace(chr(0xA0), ' ')} "
                    f"({item.get('name')})"
                    for item in outputs
                )
            )
        else:
            self.sys_outputs_label.set_text(_("No se detectaron salidas de audio."))

    def _render_turns(self, turns: list[dict[str, Any]], cfg: dict[str, Any]) -> None:
        signature = tuple(
            (
                turn.get("id"),
                turn.get("side"),
                turn.get("status"),
                turn.get("source_text"),
                turn.get("translated_text"),
                turn.get("latency_ms"),
                turn.get("live"),
                turn.get("error"),
                tuple(turn.get("warnings") or []),
            )
            for turn in turns[-12:]
        )
        if signature == self._last_turns_sig:
            return
        self._last_turns_sig = signature

        child = self.turns_box.get_first_child()
        while child is not None:
            self.turns_box.remove(child)
            child = self.turns_box.get_first_child()

        if not turns:
            self.turns_box.append(
                _label(
                    _("Aún no hay turnos. Inicia el puente y habla con naturalidad; "
                    "cada intervención aparecerá aquí."),
                    css="muted",
                    wrap=True,
                    xalign=0.0,
                )
            )
            return

        for turn in reversed(turns[-8:]):
            self.turns_box.append(self._build_turn_card(turn, cfg))

    def _build_turn_card(self, turn: dict[str, Any], cfg: dict[str, Any]) -> Gtk.Widget:
        card = _box(spacing=5, css="turn-card")
        head = _box(Gtk.Orientation.HORIZONTAL, 8)
        side = str(turn.get("side") or "a")
        badge = _label(
            SIDE_BADGES.get(side, side),
            css=f"side-badge side-{side}-badge",
        )
        badge.set_valign(Gtk.Align.CENTER)
        head.append(badge)
        source_lang = str(turn.get("source_lang") or "")
        target_lang = str(turn.get("target_lang") or "")
        lang_text = (
            f"{_lang_short(source_lang)} → {_lang_short(target_lang)}"
            if source_lang or target_lang
            else ""
        )
        head.append(_label(lang_text, css="muted"))
        head.append(_label("", css="muted"))  # separador flexible
        spacer = head.get_last_child()
        if spacer is not None:
            spacer.set_hexpand(True)
        ts = turn.get("ts")
        if turn.get("live"):
            head.append(_label(_("En curso…"), css="muted"))
        elif isinstance(ts, (int, float)):
            head.append(
                _label(time.strftime("%H:%M:%S", time.localtime(ts)), css="muted")
            )
        card.append(head)

        status = str(turn.get("status") or "processing")
        error = str(turn.get("error") or "")
        translated = str(turn.get("translated_text") or "").strip()
        source_text = str(turn.get("source_text") or "").strip()
        if status in ("processing", "cancelled") and not translated:
            card.append(_label(TURN_STATUS_LABELS.get(status, "Procesando…"), css="muted", wrap=True, xalign=0.0))
        elif translated:
            card.append(_label(translated, css="turn-translation", wrap=True, xalign=0.0))
        elif error:
            card.append(_label(_('Error: {0}', error), css="error-text", wrap=True, xalign=0.0))
        elif status == "done":
            card.append(
                _label(
                    _("Voz traducida reproducida en el otro lado.")
                    if not cfg.get("subtitles", True)
                    else _("Turno completado."),
                    css="muted",
                    wrap=True,
                    xalign=0.0,
                )
            )
        if source_text:
            card.append(
                _label(f"«{source_text}»", css="turn-source muted", wrap=True, xalign=0.0)
            )
        if error and translated:
            card.append(_label(_('Error: {0}', error), css="error-text", wrap=True, xalign=0.0))
        warnings = turn.get("warnings") or []
        first_audio = turn.get("first_audio_queued_ms")
        if isinstance(first_audio, (int, float)):
            card.append(_label(
                _('Primer audio encolado: {0} s desde el cierre del fragmento.', format(first_audio / 1000, '.2f')),
                css="muted", wrap=True, xalign=0.0,
            ))
        if warnings:
            card.append(
                _label(
                    _("Avisos: ") + "; ".join(notice(str(item)) for item in warnings),
                    css="muted",
                    wrap=True,
                    xalign=0.0,
                )
            )
        return card

    @staticmethod
    def _turn_fallback_text(turn: dict[str, Any]) -> tuple[str, str]:
        status = str(turn.get("status") or "")
        error = str(turn.get("error") or "")
        translated = str(turn.get("translated_text") or "").strip()
        source_text = str(turn.get("source_text") or "").strip()
        if error:
            translated = _('Error: {0}', error)
        elif not translated:
            translated = TURN_STATUS_LABELS.get(status, _("Esperando voz…"))
        return translated, source_text

    def _render_subtitles(self, turns: list[dict[str, Any]], enabled: bool) -> None:
        if not self.window:
            return
        groups = caption_groups(turns)
        group = groups[-1] if groups else []
        last = group[-1] if group else None
        side = ""
        previous = ""
        if last is None:
            meta = _("Subtítulos en vivo")
            translation = (
                _("Aún no hay voz traducida.")
                if enabled
                else _("Subtítulos desactivados en Ajustes.")
            )
            source = (
                _("Cuando alguno de los dos hable, verás aquí la traducción.")
                if enabled
                else _("Activa «Generar subtítulos» para ver el texto de la conversación.")
            )
        else:
            side = str(last.get("side") or "a")
            src = str(last.get("source_lang") or "")
            dst = str(last.get("target_lang") or "")
            meta = f"{SIDE_TITLES.get(side, side)} · {_lang_short(src)} → {_lang_short(dst)}"
            translation, source = self._turn_fallback_text(last)
            if not last.get("error"):
                translation = caption_text(group, "translated_text", 260) or translation
            source = caption_text(group, "source_text", 130)
            if len(groups) > 1:
                previous = caption_text(groups[-2], "translated_text", 110)
            if not enabled:
                translation = _("Subtítulos desactivados en Ajustes.")
        self.big_meta.set_text(meta)
        self.big_translation.set_text(translation)
        self.big_source.set_text(source)
        if self.float_window is not None:
            self.float_meta.set_text(meta)
            self.float_translation.set_text(translation)
            self.float_source.set_text(source)
            self.float_previous.set_text(previous)
            self.float_previous.set_visible(bool(previous))
            self.float_source.set_visible(bool(source))
            for name in ("a", "b"):
                if name == side:
                    self.float_meta.add_css_class(f"side-{name}-caption")
                else:
                    self.float_meta.remove_css_class(f"side-{name}-caption")
            sides = (self._last_bridge or {}).get("sides") or {}
            states = [str(info.get("state")) for info in sides.values() if isinstance(info, dict)]
            busy = next((name for name in ("capturing", "processing", "speaking") if name in states), "")
            self.float_state.set_text(STATE_LABELS.get(busy, ""))
            self._scale_float_text()

    def _scale_float_text(self) -> None:
        """La letra crece con la ventana flotante."""
        width = self.float_window.get_width() or 780
        height = self.float_window.get_height() or 190
        scale = max(0.8, min(2.0, min(width / 780, height / 190)))
        for label, points in ((self.float_previous, 11), (self.float_translation, 19), (self.float_source, 10)):
            attributes = Pango.AttrList()
            attributes.insert(Pango.attr_size_new(int(points * scale * Pango.SCALE)))
            label.set_attributes(attributes)

    def _update_float_visibility(self) -> None:
        if self.float_window is None:
            return
        running = bool((self._last_bridge or {}).get("running"))
        subtitles_on = bool(self.config.get("subtitles", True))
        should_show = (
            self.daemon_connected
            and running
            and self._float_enabled
            and not self._float_dismissed
            and subtitles_on
        )
        if should_show and not self._float_visible:
            self.float_window.present()
            self._float_visible = True
        elif not should_show and self._float_visible:
            self.float_window.hide()
            self._float_visible = False


def main(argv: list[str] | None = None) -> int:
    app = SeamlessDesktopApp()
    status = int(app.run(argv if argv is not None else sys.argv))
    if app.restart_requested:
        os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]])
    return status


if __name__ == "__main__":
    raise SystemExit(main())
