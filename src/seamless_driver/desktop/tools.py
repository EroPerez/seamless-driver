"""Herramientas de la web en la app GTK: conversación, texto y archivos de voz.

Usa las mismas rutas del servicio local que la web. La conversación captura el
micrófono físico y suena por la salida elegidos en Ajustes.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk, Pango  # noqa: E402

from seamless_driver.audio.bridge import VadSegmenter, pcm16_rms, pcm16_to_wav  # noqa: E402
from seamless_driver.audio.capture import capture_command, file_command  # noqa: E402
from seamless_driver.desktop.combo import AutoComboRow  # noqa: E402
from seamless_driver.i18n import _  # noqa: E402

RATE = 16000
FRAME_BYTES = RATE // 50 * 2  # 20 ms, mono, 16 bits
TOOLS = ("live", "text", "voice")


def call(base_url: str, path: str, body: bytes, content_type: str, timeout: float = 180) -> tuple[bytes, dict]:
    """POST al servicio local; devuelve el cuerpo y las cabeceras."""
    request = urllib.request.Request(
        base_url + path, data=body, headers={"Content-Type": content_type}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        with exc:
            try:
                message = json.loads(exc.read())["error"]
            except (ValueError, KeyError, TypeError):
                message = _("el servicio local respondió {0}", exc.code)
        raise RuntimeError(message) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(_("No se puede conectar con el servicio local: {0}", getattr(exc, "reason", exc))) from exc


def call_json(base_url: str, path: str, payload: dict) -> tuple[bytes, dict]:
    return call(base_url, path, json.dumps(payload).encode(), "application/json")


def temp_wav(data: bytes) -> str:
    handle, path = tempfile.mkstemp(suffix=".wav", prefix="seamless-")
    with os.fdopen(handle, "wb") as file:
        file.write(data)
    return path


def label(text: str = "", *css: str, wrap: bool = True) -> Gtk.Label:
    widget = Gtk.Label(label=text, xalign=0.0, wrap=wrap, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=False)
    for name in css:
        widget.add_css_class(name)
    return widget


def button(text: str, icon: str, action, *css: str) -> Gtk.Button:
    widget = Gtk.Button(child=Adw.ButtonContent(label=text, icon_name=icon))
    for name in css:
        widget.add_css_class(name)
    widget.connect("clicked", lambda *_args: action())
    return widget


def text_area(height: int = 150) -> tuple[Gtk.ScrolledWindow, Gtk.TextView]:
    view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=10, bottom_margin=10,
                        left_margin=12, right_margin=12)
    scroll = Gtk.ScrolledWindow(child=view, min_content_height=height)
    scroll.add_css_class("card")
    return scroll, view


def view_text(view: Gtk.TextView) -> str:
    buffer = view.get_buffer()
    return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).strip()


def voice_spin(value: int) -> Adw.SpinRow:
    row = Adw.SpinRow.new_with_range(0, 199, 1)
    row.set_title(_("Voz (0–199)"))
    row.set_value(value)
    return row


class Player(Gtk.Box):
    """Reproductor de un audio, como el <audio controls> de la web."""

    def __init__(self) -> None:
        super().__init__(visible=False)
        self.controls = Gtk.MediaControls(hexpand=True)
        self.append(self.controls)
        self.temporary = ""

    def load(self, path: str, *, temporary: bool = False, autoplay: bool = False) -> None:
        self.clear()
        self.temporary = path if temporary else ""
        stream = Gtk.MediaFile.new_for_filename(path)
        self.controls.set_media_stream(stream)
        self.set_visible(True)
        if autoplay:
            stream.play()

    def clear(self) -> None:
        stream = self.controls.get_media_stream()
        if stream is not None:
            stream.pause()
        self.controls.set_media_stream(None)
        if self.temporary:
            try:
                os.unlink(self.temporary)
            except OSError:
                pass
        self.temporary = ""
        self.set_visible(False)


class ToolsWindow(Adw.Window):
    """``app`` es la aplicación principal: de ella salen ajustes, idiomas y servicio."""

    def __init__(self, app, base_url: str, lang_codes: list[str], lang_labels: list[str]) -> None:
        super().__init__(application=app, title=_("Herramientas — Seamless Driver"),
                         default_width=900, default_height=760, hide_on_close=True)
        self.app, self.base_url = app, base_url
        self.codes, self.labels = lang_codes, lang_labels
        self._stop = threading.Event()
        self._stop.set()
        self._processes: list[subprocess.Popen] = []
        self.side = "a"
        self.holding = ""  # lado que habla en «pulsar para hablar»
        self.turns = 0
        self.file: Gio.File | None = None

        self.stack = Adw.ViewStack(vexpand=True)
        for name, title, icon, page in (
            ("live", _("Conversación"), "system-users-symbolic", self._build_live()),
            ("text", _("Traducir texto"), "accessories-dictionary-symbolic", self._build_text()),
            ("voice", _("Archivos y voz"), "audio-x-generic-symbolic", self._build_voice()),
        ):
            clamp = Adw.Clamp(maximum_size=760, child=page, margin_top=18, margin_bottom=18,
                              margin_start=16, margin_end=16)
            scroll = Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER)
            self.stack.add_titled(scroll, name, title).set_icon_name(icon)

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE))
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(self.stack)
        self.toasts = Adw.ToastOverlay(child=toolbar)
        self.set_content(self.toasts)
        self.connect("close-request", lambda *_args: self.shutdown() or False)

    # -- comunes ---------------------------------------------------------------

    def show_tool(self, name: str) -> None:
        self.stack.set_visible_child_name(name)
        self._sync_languages()
        self.present()

    def toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=4))

    def shutdown(self) -> None:
        self.stop_session()
        for player in (self.preview, self.result_player, self.tts_player, self.speak_player):
            player.clear()

    def run_async(self, work, done, failed) -> None:
        def worker() -> None:
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001 - se muestra en la ventana
                GLib.idle_add(lambda error=exc: failed(str(error)) and False)
            else:
                GLib.idle_add(lambda value=result: done(value) and False)

        threading.Thread(target=worker, daemon=True).start()

    def language_row(self, title: str, code: str) -> AutoComboRow:
        row = AutoComboRow()
        row.set_title(title)
        row.set_model(Gtk.StringList.new(self.labels))
        if code in self.codes:
            row.set_selected(self.codes.index(code))
        return row

    def code_of(self, row: AutoComboRow) -> str:
        return self.codes[row.get_selected()]

    def rows(self, *rows: Gtk.Widget) -> Gtk.ListBox:
        box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        box.add_css_class("boxed-list")
        for row in rows:
            box.append(row)
        return box

    # -- conversación ----------------------------------------------------------

    def _build_live(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        config = self.app.config
        self.live_a = self.language_row(_("Lado A"), str(config.get("language_a")))
        self.live_b = self.language_row(_("Lado B"), str(config.get("language_b")))
        for row, main in ((self.live_a, self.app.row_lang_a), (self.live_b, self.app.row_lang_b)):
            # El cambio pasa por Ajustes, que ya lo guarda.
            row.connect("notify::selected", lambda r, _p, m=main: m.set_selected(r.get_selected()))
        page.append(self.rows(self.live_a, self.live_b))

        options = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        self.mode_hands = Gtk.ToggleButton(label=_("Manos libres"), active=True)
        self.mode_ptt = Gtk.ToggleButton(label=_("Pulsar para hablar"), group=self.mode_hands)
        modes = Gtk.Box()
        modes.add_css_class("linked")
        modes.append(self.mode_hands)
        modes.append(self.mode_ptt)
        self.mode_hands.connect("toggled", lambda *_args: self._set_holding(""))
        options.append(modes)
        options.append(button(_("Intercambiar idiomas"), "object-flip-horizontal-symbolic", self._swap_sides))
        page.append(options)

        pads = Gtk.Box(spacing=14, homogeneous=True)
        self.pads = {}
        for side in ("a", "b"):
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                              margin_top=18, margin_bottom=18)
            name = Gtk.Label(label=_("Lado A") if side == "a" else _("Lado B"))
            name.add_css_class("title-3")
            hint = Gtk.Label(label=_("En espera"))
            hint.add_css_class("dim-label")
            content.append(Gtk.Image(icon_name="audio-input-microphone-symbolic", pixel_size=48))
            content.append(name)
            content.append(hint)
            pad = Gtk.Button(child=content)
            pad.add_css_class("card")
            pad.connect("clicked", lambda _b, s=side: self._pad_clicked(s))
            self.pads[side] = (pad, hint)
            pads.append(pad)
        page.append(pads)

        self.session_button = Gtk.Button(halign=Gtk.Align.CENTER)
        self.session_button.add_css_class("pill")
        self.session_button.connect("clicked", lambda *_args: self._toggle_session())
        page.append(self.session_button)
        self.live_status = label(_("Pulsa iniciar y habla cuando tu lado esté activo."), "dim-label")
        self.live_status.set_xalign(0.5)
        page.append(self.live_status)

        head = Gtk.Box(spacing=8)
        title = label(_("Conversación"), "heading")
        title.set_hexpand(True)
        head.append(title)
        head.append(button(_("Limpiar"), "user-trash-symbolic", self._clear_turns, "flat"))
        page.append(head)
        self.turn_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.append(self.turn_list)
        self._update_session_button()
        return page

    def _sync_languages(self) -> None:
        for row, main in ((self.live_a, self.app.row_lang_a), (self.live_b, self.app.row_lang_b)):
            row.set_selected(main.get_selected())

    def _swap_sides(self) -> None:
        a, b = self.live_a.get_selected(), self.live_b.get_selected()
        voice_a, voice_b = self.app.row_speaker_a.get_value(), self.app.row_speaker_b.get_value()
        self.live_a.set_selected(b)
        self.live_b.set_selected(a)
        self.app.row_speaker_a.set_value(voice_b)
        self.app.row_speaker_b.set_value(voice_a)

    def _update_session_button(self) -> None:
        running = not self._stop.is_set()
        self.session_button.set_child(Adw.ButtonContent(
            label=_("Terminar conversación") if running else _("Iniciar conversación"),
            icon_name="media-playback-stop-symbolic" if running else "audio-input-microphone-symbolic"))
        self.session_button.remove_css_class("suggested-action" if running else "destructive-action")
        self.session_button.add_css_class("destructive-action" if running else "suggested-action")

    def _state(self, side: str, hint: str, status: str) -> None:
        for name, (pad, label_widget) in self.pads.items():
            label_widget.set_text(hint if name == side else _("En espera"))
            if name == side and not self._stop.is_set():
                pad.add_css_class("suggested-action")
            else:
                pad.remove_css_class("suggested-action")
        self.live_status.set_text(status)

    def _pad_clicked(self, side: str) -> None:
        if self.mode_ptt.get_active():
            if self._stop.is_set():
                self.start_session(side)
            self._set_holding("" if self.holding == side else side)
        else:
            self.side = side
            if not self._stop.is_set():
                self._state(side, _("Escuchando"), _("Habla cuando quieras."))

    def _set_holding(self, side: str) -> None:
        self.holding = side
        if side:
            self.side = side
        if not self._stop.is_set() and self.mode_ptt.get_active() and not side:
            self.live_status.set_text(_("Pulsa un lado para hablar y vuelve a pulsarlo para enviar."))

    def _toggle_session(self) -> None:
        if self._stop.is_set():
            self.start_session(self.side)
        else:
            self.stop_session()

    def start_session(self, side: str) -> None:
        if (self.app._last_bridge or {}).get("running"):
            self.toast(_("Detén el puente de la llamada antes: usan el mismo micrófono."))
            return
        self.side = side
        self._stop = threading.Event()
        self._update_session_button()
        self._state(side, _("Escuchando"), _("Habla cuando quieras.") if self.mode_hands.get_active()
                    else _("Pulsa un lado para hablar y vuelve a pulsarlo para enviar."))
        threading.Thread(target=self._session, args=(self._stop,), daemon=True).start()

    def stop_session(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        self.holding = ""
        for process in list(self._processes):
            process.kill()
        self._update_session_button()
        self._state("", "", _("Conversación terminada."))

    def _spawn(self, command: list[str], **options) -> subprocess.Popen:
        process = subprocess.Popen(command, stderr=subprocess.DEVNULL, **options)
        self._processes.append(process)
        return process

    def _finish(self, process: subprocess.Popen) -> None:
        process.kill()
        process.wait()
        if process.stdout:
            process.stdout.close()
        self._processes.remove(process)

    def _capture(self, stop: threading.Event) -> tuple[bytes, str]:
        """Graba una intervención; devuelve su PCM y el lado que habló."""
        config = self.app.config
        source = str(config.get("physical_mic") or "@DEFAULT_SOURCE@")
        process = self._spawn(capture_command(source, self.side, RATE, 1), stdout=subprocess.PIPE)
        vad = VadSegmenter(
            threshold=config.get("vad_threshold", 0.018), silence_ms=config.get("silence_ms", 700),
            min_utterance_ms=config.get("min_utterance_ms", 350),
            max_utterance_ms=config.get("max_utterance_ms", 12000))
        held, holder = [], ""
        try:
            while not stop.is_set():
                frame = process.stdout.read(FRAME_BYTES)
                if len(frame) < FRAME_BYTES:
                    if not stop.is_set():
                        raise RuntimeError(_("No se puede leer el micrófono."))
                    break
                if self.mode_ptt.get_active():
                    if self.holding:
                        holder = self.holding
                        held.append(frame)
                        GLib.idle_add(lambda s=holder: self._state(s, _("Detectando voz"), _("Pulsa otra vez para enviar.")))
                    elif held:
                        return b"".join(held), holder
                else:
                    pcm = vad.feed(frame, pcm16_rms(frame))
                    if pcm:
                        return pcm, self.side
        finally:
            self._finish(process)
        return b"", self.side

    def _session(self, stop: threading.Event) -> None:
        try:
            while not stop.is_set():
                pcm, side = self._capture(stop)
                if pcm and not stop.is_set():
                    self._turn(stop, pcm, side)
        except Exception as exc:  # noqa: BLE001 - se muestra en la ventana
            message = str(exc)
            GLib.idle_add(lambda: (self.stop_session(), self.toast(message)) and False)

    def _turn(self, stop: threading.Event, pcm: bytes, side: str) -> None:
        other = "b" if side == "a" else "a"
        source = self.code_of(self.live_a if side == "a" else self.live_b)
        target = self.code_of(self.live_b if side == "a" else self.live_a)
        GLib.idle_add(lambda: self._state(side, _("Traduciendo"), _("Traduciendo…")))
        wav = pcm16_to_wav(pcm, RATE)
        try:
            raw, _headers = call(self.base_url, f"/api/conversation/turn?direction={side}2{other}", wav, "audio/wav")
        except RuntimeError as exc:
            message = str(exc)
            GLib.idle_add(lambda: self.toast(_("No se pudo traducir el turno: {0}", message)) and False)
            return
        if stop.is_set():
            return
        data = json.loads(raw)
        path = temp_wav(base64.b64decode(data["audio_base64"]))
        entry = {"original": data.get("source_text") or "", "translated": data.get("translated_text") or ""}
        GLib.idle_add(self._add_turn, side, path, entry, data.get("latency_ms"))
        GLib.idle_add(lambda: self._state(other, _("Reproduciendo"), _("Reproduciendo")))
        output = str(self.app.config.get("physical_output") or "@DEFAULT_SINK@")
        process = self._spawn(file_command(path, output))
        process.wait()
        self._processes.remove(process)
        if data.get("needs_transcript") and not stop.is_set():
            query = urllib.parse.urlencode({"source_lang": source, "target_lang": target,
                                            "translated_text": entry["translated"]})
            try:
                raw, _headers = call(self.base_url, f"/api/conversation/transcript?{query}", wav, "audio/wav")
                text = json.loads(raw)
                GLib.idle_add(self._set_turn_text, entry, text.get("source_text"), text.get("translated_text"))
            except RuntimeError as exc:
                GLib.idle_add(self._set_turn_text, entry, _("No se pudo transcribir: {0}", str(exc)), "")
        if not stop.is_set():
            self.side = other if self.app.config.get("auto_turn", True) else side
            current = self.side
            GLib.idle_add(lambda: self._state(current, _("Escuchando"), _("Habla cuando quieras.")))

    def _add_turn(self, side: str, path: str, entry: dict, latency) -> bool:
        card = Gtk.Box(spacing=12)
        card.add_css_class("card")
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True,
                        margin_top=10, margin_bottom=10, margin_start=12)
        other = "B" if side == "a" else "A"
        texts.append(label(f"{side.upper()} → {other} · {latency or 0} ms", "dim-label", "caption"))
        entry["translated_label"] = label(entry["translated"], "heading")
        entry["original_label"] = label(entry["original"], "dim-label")
        texts.append(entry["translated_label"])
        texts.append(entry["original_label"])
        card.append(texts)
        replay = button("", "media-playback-start-symbolic",
                        lambda: subprocess.Popen(file_command(path, str(
                            self.app.config.get("physical_output") or "@DEFAULT_SINK@"))), "flat")
        replay.set_child(Gtk.Image(icon_name="media-playback-start-symbolic"))
        replay.set_tooltip_text(_("Volver a reproducir"))
        replay.set_valign(Gtk.Align.CENTER)
        card.append(replay)
        card.path = path
        self.turn_list.prepend(card)
        return False

    def _set_turn_text(self, entry: dict, original: str | None, translated: str | None) -> bool:
        if "original_label" in entry:
            entry["original_label"].set_text(original or _("(sin voz detectada)"))
            entry["translated_label"].set_text(translated or entry["translated"])
        return False

    def _clear_turns(self) -> None:
        while (card := self.turn_list.get_first_child()) is not None:
            try:
                os.unlink(card.path)
            except OSError:
                pass
            self.turn_list.remove(card)

    # -- traducir texto --------------------------------------------------------

    def _build_text(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        config = self.app.config
        endpoint = Gtk.Box(halign=Gtk.Align.END)
        endpoint.add_css_class("linked")
        self.use_translate = Gtk.ToggleButton(label="/v1/translate", active=True)
        endpoint.append(self.use_translate)
        endpoint.append(Gtk.ToggleButton(label="/v1/responses", group=self.use_translate))
        page.append(endpoint)

        self.text_from = self.language_row(_("Origen"), str(config.get("language_a")))
        self.text_to = self.language_row(_("Destino"), str(config.get("language_b")))
        page.append(self.rows(self.text_from, self.text_to))
        swap = button(_("Intercambiar idiomas"), "object-flip-vertical-symbolic", self._swap_text)
        swap.set_halign(Gtk.Align.CENTER)
        page.append(swap)

        scroll, self.text_input = text_area()
        page.append(scroll)
        foot = Gtk.Box(spacing=8)
        count = label(_("{0} caracteres", 0), "dim-label")
        count.set_hexpand(True)
        self.text_input.get_buffer().connect(
            "changed", lambda buffer: count.set_text(_("{0} caracteres", buffer.get_char_count())))
        self.translate_button = button(_("Traducir"), "mail-send-symbolic", self._translate, "suggested-action")
        foot.append(count)
        foot.append(self.translate_button)
        page.append(foot)

        head = Gtk.Box(spacing=8)
        title = label(_("Traducción"), "heading")
        title.set_hexpand(True)
        self.text_latency = label("", "dim-label")
        head.append(title)
        head.append(self.text_latency)
        page.append(head)
        self.text_output = label(_("La traducción aparecerá aquí."))
        self.text_output.set_selectable(True)
        page.append(self.text_output)

        self.text_voice = voice_spin(1)
        page.append(self.rows(self.text_voice))
        actions = Gtk.Box(spacing=8)
        self.speak_button = button(_("Escuchar"), "audio-volume-high-symbolic", self._speak)
        self.copy_button = button(_("Copiar"), "edit-copy-symbolic", self._copy)
        self.speak_button.set_sensitive(False)
        self.copy_button.set_sensitive(False)
        actions.append(self.speak_button)
        actions.append(self.copy_button)
        page.append(actions)
        self.speak_player = Player()
        page.append(self.speak_player)
        self.translation = ""
        return page

    def _swap_text(self) -> None:
        a, b = self.text_from.get_selected(), self.text_to.get_selected()
        self.text_from.set_selected(b)
        self.text_to.set_selected(a)

    def _translate(self) -> None:
        text = view_text(self.text_input)
        if not text:
            self.toast(_("Escribe un texto para traducir."))
            return
        payload = {"text": text, "source_lang": self.code_of(self.text_from),
                   "target_lang": self.code_of(self.text_to),
                   "endpoint": "translate" if self.use_translate.get_active() else "responses"}
        self.translate_button.set_sensitive(False)
        self.text_latency.set_text("")

        def done(result) -> None:
            data = json.loads(result[0])
            self.translation = data["translated_text"]
            self.text_output.set_text(self.translation)
            self.text_latency.set_text(f"{data['latency_ms']} ms · {data['endpoint']}")
            for widget in (self.translate_button, self.speak_button, self.copy_button):
                widget.set_sensitive(True)

        def failed(message: str) -> None:
            self.translation = ""
            self.text_output.set_text(_("No se pudo traducir: {0}", message))
            self.translate_button.set_sensitive(True)
            self.speak_button.set_sensitive(False)
            self.copy_button.set_sensitive(False)

        self.run_async(lambda: call_json(self.base_url, "/api/translate", payload), done, failed)

    def _speak(self) -> None:
        payload = {"text": self.translation, "target_lang": self.code_of(self.text_to),
                   "speaker_id": int(self.text_voice.get_value())}
        self.speak_button.set_sensitive(False)

        def done(result) -> None:
            self.speak_button.set_sensitive(True)
            self.speak_player.load(temp_wav(result[0]), temporary=True, autoplay=True)

        def failed(message: str) -> None:
            self.speak_button.set_sensitive(True)
            self.toast(_("No se pudo sintetizar la voz: {0}", message))

        self.run_async(lambda: call_json(self.base_url, "/api/tts", payload), done, failed)

    def _copy(self) -> None:
        self.get_clipboard().set(self.translation)
        self.toast(_("Traducción copiada"))

    # -- archivos y voz --------------------------------------------------------

    def _build_voice(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        config = self.app.config
        page.append(label(_("Audio → texto / audio"), "title-4"))
        self.file_button = button(_("Elige un audio"), "document-open-symbolic", self._choose_file, "pill")
        page.append(self.file_button)
        self.preview = Player()
        page.append(self.preview)
        self.voice_source = self.language_row(_("Idioma origen"), str(config.get("language_a")))
        self.voice_target = self.language_row(_("Idioma destino"), str(config.get("language_b")))
        self.voice_speaker = voice_spin(1)
        page.append(self.rows(self.voice_source, self.voice_target, self.voice_speaker))
        actions = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self.asr_button = button(_("Transcribir"), "audio-input-microphone-symbolic", self._transcribe,
                                 "suggested-action")
        self.s2st_button = button(_("Traducir voz (S2ST)"), "media-playback-start-symbolic", self._speech_translate)
        for widget in (self.asr_button, self.s2st_button):
            widget.set_sensitive(False)
            actions.append(widget)
        page.append(actions)
        self.voice_result = label("")
        self.voice_result.set_selectable(True)
        page.append(self.voice_result)
        self.result_player = Player()
        page.append(self.result_player)

        page.append(label(_("Texto → voz"), "title-4"))
        scroll, self.tts_input = text_area(110)
        page.append(scroll)
        self.tts_lang = self.language_row(_("Idioma"), str(config.get("language_b")))
        self.tts_speaker = voice_spin(0)
        page.append(self.rows(self.tts_lang, self.tts_speaker))
        self.tts_button = button(_("Generar voz"), "audio-volume-high-symbolic", self._synthesize, "suggested-action")
        self.tts_button.set_halign(Gtk.Align.CENTER)
        page.append(self.tts_button)
        self.tts_player = Player()
        page.append(self.tts_player)
        self.tts_status = label("", "dim-label")
        page.append(self.tts_status)
        return page

    def _choose_file(self) -> None:
        audio = Gtk.FileFilter(name=_("Audio"))
        audio.add_mime_type("audio/*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(audio)
        dialog = Gtk.FileDialog(title=_("Elige un audio"), filters=filters)

        def chosen(source, result) -> None:
            try:
                file = source.open_finish(result)
            except GLib.Error:
                return  # cancelado
            self.set_file(file)

        dialog.open(self, None, chosen)

    def set_file(self, file: Gio.File) -> None:
        self.file = file
        self.file_button.set_child(Adw.ButtonContent(label=file.get_basename(), icon_name="audio-x-generic-symbolic"))
        self.preview.load(file.get_path())
        self.asr_button.set_sensitive(True)
        self.s2st_button.set_sensitive(True)
        self.voice_result.set_text("")
        self.result_player.clear()

    def _file_request(self, path: str, params: dict) -> tuple[bytes, dict]:
        with open(self.file.get_path(), "rb") as handle:
            data = handle.read()
        query = urllib.parse.urlencode({**params, "filename": self.file.get_basename()})
        return call(self.base_url, f"{path}?{query}", data, "application/octet-stream")

    def _transcribe(self) -> None:
        language = self.code_of(self.voice_source)
        self.asr_button.set_sensitive(False)
        self.voice_result.set_text(_("Transcribiendo…"))

        def done(result) -> None:
            data = json.loads(result[0])
            self.asr_button.set_sensitive(True)
            self.voice_result.set_text(_("Transcripción · ASR ({0} ms)", data["latency_ms"])
                                       + "\n" + (data.get("text") or _("(sin texto)")))

        def failed(message: str) -> None:
            self.asr_button.set_sensitive(True)
            self.voice_result.set_text(_("No se pudo transcribir: {0}", message))

        self.run_async(lambda: self._file_request("/api/asr", {"language": language}), done, failed)

    def _speech_translate(self) -> None:
        params = {"source_lang": self.code_of(self.voice_source), "target_lang": self.code_of(self.voice_target),
                  "speaker_id": int(self.voice_speaker.get_value())}
        self.s2st_button.set_sensitive(False)
        self.voice_result.set_text(_("Traduciendo voz…"))

        def done(result) -> None:
            self.s2st_button.set_sensitive(True)
            latency = result[1].get("X-Latency-Ms")
            self.voice_result.set_text(_("Voz traducida · S2ST {0}", f"({latency} ms)" if latency else ""))
            self.result_player.load(temp_wav(result[0]), temporary=True, autoplay=True)

        def failed(message: str) -> None:
            self.s2st_button.set_sensitive(True)
            self.voice_result.set_text(_("No se pudo traducir la voz: {0}", message))

        self.run_async(lambda: self._file_request("/api/s2st", params), done, failed)

    def _synthesize(self) -> None:
        text = view_text(self.tts_input)
        if not text:
            self.toast(_("Escribe un texto para sintetizar."))
            return
        language, speaker = self.code_of(self.tts_lang), int(self.tts_speaker.get_value())
        payload = {"text": text, "target_lang": language, "speaker_id": speaker}
        self.tts_button.set_sensitive(False)
        self.tts_status.set_text(_("Generando voz…"))

        def done(result) -> None:
            self.tts_button.set_sensitive(True)
            self.tts_status.set_text(_("Voz lista en {0} · voz {1} · {2} ms", language, speaker,
                                       result[1].get("X-Latency-Ms", "—")))
            self.tts_player.load(temp_wav(result[0]), temporary=True, autoplay=True)

        def failed(message: str) -> None:
            self.tts_button.set_sensitive(True)
            self.tts_status.set_text(_("No se pudo generar la voz: {0}", message))

        self.run_async(lambda: call_json(self.base_url, "/api/tts", payload), done, failed)
