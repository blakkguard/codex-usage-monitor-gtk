from __future__ import annotations

from datetime import datetime
import ctypes
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

EARLY_SETTINGS_PATH = Path.home() / ".config" / "codex-usage-monitor" / "settings.json"


def _early_setting_enabled(key: str) -> bool:
    try:
        data = json.loads(EARLY_SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return bool(data.get(key, False))


if _early_setting_enabled("keep_above") and os.environ.get("DISPLAY"):
    os.environ["GDK_BACKEND"] = "x11"

import gi

gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "4.0")
try:
    gi.require_version("GdkX11", "4.0")
except ValueError:
    pass
from gi.repository import Adw, Gio, GLib, Gtk, Pango, Gdk, GdkPixbuf
try:
    from gi.repository import GdkX11
except ImportError:
    GdkX11 = None

from .data import LimitWindow, UsageSnapshot, load_usage


APP_ID = "io.github.aj.CodexUsageWidget"
APP_NAME = "Codex Usage Monitor"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DESKTOP_FILE_NAME = f"{APP_ID}.desktop"
AUTOSTART_ENTRY = Path.home() / ".config" / "autostart" / f"{APP_ID}.desktop"
APPLICATIONS_ENTRY = Path.home() / ".local" / "share" / "applications" / DESKTOP_FILE_NAME
LOCAL_ICON_ROOT = Path.home() / ".local" / "share" / "icons" / "hicolor"
LOCAL_ICON_PNG = LOCAL_ICON_ROOT / "256x256" / "apps" / "codex-usage-widget.png"
LOCAL_ICON_SVG = LOCAL_ICON_ROOT / "scalable" / "apps" / "codex-usage-widget.svg"
LEGACY_AUTOSTART_ENTRY = Path.home() / ".config" / "autostart" / "com.blakkguard.CodexUsageMonitor.desktop"
LEGACY_APPLICATIONS_ENTRY = (
    Path.home() / ".local" / "share" / "applications" / "com.blakkguard.CodexUsageMonitor.desktop"
)
CONFIG_DIR = Path.home() / ".config" / "codex-usage-monitor"
SETTINGS_PATH = CONFIG_DIR / "settings.json"
ICON_DIR = PROJECT_ROOT / "icons"
COLOR_ICON_PATH = ICON_DIR / "codex_usage_widget_color.svg"
APP_ICON_NAME = "codex-usage-widget"
RUN_SCRIPT = PROJECT_ROOT / "run.sh"


DEFAULT_SETTINGS: dict[str, object] = {
    "autostart_enabled": False,
    "keep_above": False,
    "theme": "system",
    "layout": "horizontal",
    "show_model": True,
    "show_used": True,
    "show_free": True,
    "show_countdown": True,
    "show_updated": True,
}


THEME_CHOICES = ("system", "dark", "light")
LAYOUT_CHOICES = ("horizontal", "stacked")


def _startup_setting_enabled(key: str) -> bool:
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return bool(DEFAULT_SETTINGS.get(key, False))
    return bool(data.get(key, DEFAULT_SETTINGS.get(key, False)))


if _startup_setting_enabled("keep_above") and os.environ.get("DISPLAY"):
    Gdk.set_allowed_backends("x11")


def _duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def _ago(dt: datetime | None, now: datetime) -> str:
    if dt is None:
        return "never"
    seconds = (now - dt).total_seconds()
    if seconds < 0:
        seconds = 0
    if seconds < 60:
        return "just now"
    return f"{_duration(seconds)} ago"


def _reset_text(window: LimitWindow, now: datetime) -> tuple[str, str]:
    if not window.has_data:
        return "waiting", "no local data"
    assert window.reset_at is not None
    used = f"{window.used_percent}%"
    seconds = (window.reset_at - now).total_seconds()
    if seconds <= 0:
        return used, "reset passed"
    return used, _duration(seconds)


def _usage_class(window: LimitWindow) -> str:
    if window.used_percent is None:
        return ""
    free = 100 - window.used_percent
    if free <= 15:
        return "error"
    if free <= 25:
        return "warning"
    return ""


def _load_settings() -> dict[str, object]:
    settings = dict(DEFAULT_SETTINGS)
    try:
        loaded = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return settings
    if isinstance(loaded, dict):
        settings.update({key: value for key, value in loaded.items() if key in settings})
    return settings


def _save_settings(settings: dict[str, object]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(settings, indent=2, sort_keys=True), encoding="utf-8")


def _desktop_entry() -> str:
    return "\n".join(
        [
            "[Desktop Entry]",
            f"Name={APP_NAME}",
            f"Exec={RUN_SCRIPT}",
            f"Icon={APP_ICON_NAME}",
            "Type=Application",
            "Categories=Utility;",
            "StartupNotify=true",
            "Terminal=false",
            "Hidden=false",
            f"StartupWMClass={APP_ID}",
            "",
        ]
    )


def _autostart_entry() -> str:
    return "\n".join(
        [
            line
            for line in _desktop_entry().splitlines()
            if line not in {"StartupNotify=true", "Categories=Utility;"}
        ]
        + [
            "X-GNOME-Autostart-enabled=true",
            "X-GNOME-Autostart-Delay=2",
            "",
        ]
    )


def _run_optional_command(command: list[str]) -> None:
    if shutil.which(command[0]) is None:
        return
    try:
        subprocess.run(command, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def _install_user_icon() -> None:
    if not COLOR_ICON_PATH.exists():
        return

    try:
        LOCAL_ICON_SVG.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(COLOR_ICON_PATH, LOCAL_ICON_SVG)
    except OSError:
        return

    try:
        LOCAL_ICON_PNG.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(COLOR_ICON_PATH), 256, 256, True)
        pixbuf.savev(str(LOCAL_ICON_PNG), "png", [], [])
    except Exception:
        pass

    if not LOCAL_ICON_PNG.exists() and shutil.which("rsvg-convert") is not None:
        try:
            subprocess.run(
                [
                    "rsvg-convert",
                    "-w",
                    "256",
                    "-h",
                    "256",
                    "-o",
                    str(LOCAL_ICON_PNG),
                    str(COLOR_ICON_PATH),
                ],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _install_user_desktop_files() -> None:
    _install_user_icon()
    _safe_unlink(LEGACY_APPLICATIONS_ENTRY)
    _safe_unlink(LEGACY_AUTOSTART_ENTRY)
    try:
        APPLICATIONS_ENTRY.parent.mkdir(parents=True, exist_ok=True)
        APPLICATIONS_ENTRY.write_text(_desktop_entry(), encoding="utf-8")
    except OSError:
        return
    _run_optional_command(["update-desktop-database", str(APPLICATIONS_ENTRY.parent)])
    _run_optional_command(["gtk-update-icon-cache", str(LOCAL_ICON_ROOT)])


def _sync_autostart(enabled: bool) -> None:
    if enabled:
        _install_user_desktop_files()
        try:
            AUTOSTART_ENTRY.parent.mkdir(parents=True, exist_ok=True)
            AUTOSTART_ENTRY.write_text(_autostart_entry(), encoding="utf-8")
        except OSError:
            pass
        return
    _safe_unlink(AUTOSTART_ENTRY)


def _theme_index(theme: object) -> int:
    if theme in THEME_CHOICES:
        return THEME_CHOICES.index(theme)
    return 0


def _layout_index(layout: object) -> int:
    if layout in LAYOUT_CHOICES:
        return LAYOUT_CHOICES.index(layout)
    return 0


def _system_prefers_dark() -> bool:
    try:
        settings = Gio.Settings.new("org.gnome.desktop.interface")
        return settings.get_string("color-scheme") == "prefer-dark"
    except GLib.Error:
        pass

    gtk_settings = Gtk.Settings.get_default()
    if gtk_settings is None:
        return False
    return bool(gtk_settings.get_property("gtk-application-prefer-dark-theme"))


def _theme_scheme(theme: str) -> Adw.ColorScheme:
    if theme == "dark":
        return Adw.ColorScheme.FORCE_DARK
    if theme == "light":
        return Adw.ColorScheme.FORCE_LIGHT
    if _system_prefers_dark():
        return Adw.ColorScheme.FORCE_DARK
    return Adw.ColorScheme.FORCE_LIGHT


class _XClientMessageData(ctypes.Union):
    _fields_ = [("l", ctypes.c_long * 5)]


class _XClientMessageEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("message_type", ctypes.c_ulong),
        ("format", ctypes.c_int),
        ("data", _XClientMessageData),
    ]


class _XEvent(ctypes.Union):
    _fields_ = [("xclient", _XClientMessageEvent), ("pad", ctypes.c_long * 24)]


def _x11_lib() -> ctypes.CDLL:
    x11 = ctypes.CDLL("libX11.so.6")
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.POINTER(_XEvent)]
    x11.XSendEvent.restype = ctypes.c_int
    x11.XTranslateCoordinates.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_ulong),
    ]
    x11.XTranslateCoordinates.restype = ctypes.c_int
    x11.XGetGeometry.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_uint),
        ctypes.POINTER(ctypes.c_uint),
        ctypes.POINTER(ctypes.c_uint),
        ctypes.POINTER(ctypes.c_uint),
    ]
    x11.XGetGeometry.restype = ctypes.c_int
    x11.XMoveWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int]
    x11.XMoveWindow.restype = ctypes.c_int
    x11.XRaiseWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x11.XRaiseWindow.restype = ctypes.c_int
    x11.XFlush.argtypes = [ctypes.c_void_p]
    x11.XFlush.restype = ctypes.c_int
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XCloseDisplay.restype = ctypes.c_int
    return x11


def _open_x11_display(x11: ctypes.CDLL) -> int:
    display_name = os.environ.get("DISPLAY")
    xdisplay = x11.XOpenDisplay(display_name.encode("utf-8") if display_name else None)
    if not xdisplay:
        raise OSError("could not open X display")
    return int(xdisplay)


def _set_x11_keep_above(display: object, surface: object, enabled: bool) -> None:
    x11 = _x11_lib()
    xdisplay = _open_x11_display(x11)
    try:
        root_window = x11.XDefaultRootWindow(xdisplay)
        window = int(surface.get_xid())
        wm_state = GdkX11.x11_get_xatom_by_name_for_display(display, "_NET_WM_STATE")
        wm_state_above = GdkX11.x11_get_xatom_by_name_for_display(display, "_NET_WM_STATE_ABOVE")

        event = _XEvent()
        event.xclient.type = 33
        event.xclient.serial = 0
        event.xclient.send_event = 1
        event.xclient.display = xdisplay
        event.xclient.window = window
        event.xclient.message_type = wm_state
        event.xclient.format = 32
        event.xclient.data.l[0] = 1 if enabled else 0
        event.xclient.data.l[1] = wm_state_above
        event.xclient.data.l[2] = 0
        event.xclient.data.l[3] = 1
        event.xclient.data.l[4] = 0

        mask = (1 << 19) | (1 << 20)
        x11.XSendEvent(xdisplay, root_window, False, mask, ctypes.byref(event))
        if enabled:
            x11.XRaiseWindow(xdisplay, window)
        x11.XFlush(xdisplay)
    finally:
        x11.XCloseDisplay(xdisplay)


def _raise_x11_window(_display: object, surface: object) -> None:
    x11 = _x11_lib()
    xdisplay = _open_x11_display(x11)
    try:
        x11.XRaiseWindow(xdisplay, int(surface.get_xid()))
        x11.XFlush(xdisplay)
    finally:
        x11.XCloseDisplay(xdisplay)


def _x11_window_geometry(surface: object) -> tuple[int, int, int, int]:
    x11 = _x11_lib()
    xdisplay = _open_x11_display(x11)
    try:
        window = int(surface.get_xid())
        root_window = x11.XDefaultRootWindow(xdisplay)
        x = ctypes.c_int()
        y = ctypes.c_int()
        child = ctypes.c_ulong()
        root = ctypes.c_ulong()
        local_x = ctypes.c_int()
        local_y = ctypes.c_int()
        width = ctypes.c_uint()
        height = ctypes.c_uint()
        border = ctypes.c_uint()
        depth = ctypes.c_uint()
        if not x11.XTranslateCoordinates(xdisplay, window, root_window, 0, 0, ctypes.byref(x), ctypes.byref(y), ctypes.byref(child)):
            raise OSError("could not read window position")
        if not x11.XGetGeometry(
            xdisplay,
            window,
            ctypes.byref(root),
            ctypes.byref(local_x),
            ctypes.byref(local_y),
            ctypes.byref(width),
            ctypes.byref(height),
            ctypes.byref(border),
            ctypes.byref(depth),
        ):
            raise OSError("could not read window size")
        return x.value, y.value, int(width.value), int(height.value)
    finally:
        x11.XCloseDisplay(xdisplay)


def _move_x11_window(surface: object, x: int, y: int) -> None:
    x11 = _x11_lib()
    xdisplay = _open_x11_display(x11)
    try:
        x11.XMoveWindow(xdisplay, int(surface.get_xid()), x, y)
        x11.XFlush(xdisplay)
    finally:
        x11.XCloseDisplay(xdisplay)


class SettingsWindow(Adw.PreferencesWindow):
    def __init__(self, parent: "UsageWindow") -> None:
        super().__init__(transient_for=parent, modal=True, title=f"{APP_NAME} Settings")
        self.parent_window = parent
        self.set_default_size(420, 420)
        self.set_hide_on_close(True)

        general_page = Adw.PreferencesPage(title="Behavior")
        general_page.set_icon_name("preferences-system-symbolic")
        general_page.set_description("Startup and window behavior")
        appearance_page = Adw.PreferencesPage(title="Appearance")
        appearance_page.set_icon_name("preferences-desktop-display-symbolic")
        appearance_page.set_description("Layout and theme")
        display_page = Adw.PreferencesPage(title="Display")
        display_page.set_icon_name("view-grid-symbolic")
        display_page.set_description("Usage fields")

        general_group = Adw.PreferencesGroup()
        appearance_group = Adw.PreferencesGroup()
        display_group = Adw.PreferencesGroup()

        general_group.add(self._switch_row("Autostart at login", "autostart_enabled"))
        general_group.add(self._switch_row("Keep above other windows", "keep_above"))

        appearance_group.add(self._dropdown_row("Layout", "layout", LAYOUT_CHOICES, _layout_index))
        appearance_group.add(self._dropdown_row("Theme", "theme", THEME_CHOICES, _theme_index))

        display_group.add(self._switch_row("Show model", "show_model"))
        display_group.add(self._switch_row("Show used percent", "show_used"))
        display_group.add(self._switch_row("Show free percent", "show_free"))
        display_group.add(self._switch_row("Show reset countdown", "show_countdown"))
        display_group.add(self._switch_row("Show last updated", "show_updated"))

        general_page.add(general_group)
        appearance_page.add(appearance_group)
        display_page.add(display_group)
        self.add(general_page)
        self.add(appearance_page)
        self.add(display_page)

    def _switch_row(self, title: str, key: str) -> Adw.ActionRow:
        row = Adw.SwitchRow(title=title)
        row.set_active(bool(self.parent_window.settings[key]))
        row.connect("notify::active", self._on_switch_changed, key)
        return row

    def _dropdown_row(
        self,
        title: str,
        key: str,
        values: tuple[str, ...],
        index_fn,
    ) -> Adw.ActionRow:
        row = Adw.ComboRow(title=title)
        model = Gtk.StringList.new([value.title() for value in values])
        row.set_model(model)
        row.set_selected(index_fn(self.parent_window.settings[key]))
        row.connect("notify::selected", self._on_dropdown_changed, key, values)
        return row

    def _on_switch_changed(self, switch: Adw.SwitchRow, _pspec: object, key: str) -> None:
        self.parent_window.set_setting(key, bool(switch.get_active()))

    def _on_dropdown_changed(
        self,
        dropdown: Adw.ComboRow,
        _pspec: object,
        key: str,
        values: tuple[str, ...],
    ) -> None:
        index = int(dropdown.get_selected())
        self.parent_window.set_setting(key, values[index] if 0 <= index < len(values) else values[0])


class UsageWindow(Adw.ApplicationWindow):
    def __init__(self, app: "UsageApp") -> None:
        super().__init__(application=app, title=APP_NAME)
        self.app = app
        self.settings = _load_settings()
        self.snapshot: UsageSnapshot = load_usage()
        self.details_visible = False
        self.settings_window: SettingsWindow | None = None
        self.system_theme_settings: Gio.Settings | None = None
        self.gtk_settings: Gtk.Settings | None = None
        self.keep_above_timer_id = 0
        self.pre_expand_geometry: tuple[int, int, int, int] | None = None

        self.set_default_size(520, 160)
        self.set_resizable(False)
        self.add_css_class("usage-window")

        display = Gdk.Display.get_default()
        if display is not None:
            icon_theme = Gtk.IconTheme.get_for_display(display)
            icon_theme.add_search_path(str(ICON_DIR))
        Gtk.Window.set_default_icon_name(APP_ICON_NAME)
        self.set_icon_name(APP_ICON_NAME)

        self.window_handle = Gtk.WindowHandle()
        self.set_content(self.window_handle)

        self.root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.root.set_margin_top(6)
        self.root.set_margin_bottom(6)
        self.root.set_margin_start(6)
        self.root.set_margin_end(6)
        self.window_handle.set_child(self.root)

        self.summary_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.summary_row.set_hexpand(True)
        self.root.append(self.summary_row)

        self.summary_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.summary_container.set_hexpand(True)
        self.summary_row.append(self.summary_container)

        self.header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.header.set_hexpand(True)
        self.summary_container.append(self.header)

        self.toggle_button = Gtk.Button()
        self.toggle_button.add_css_class("flat")
        self.toggle_button.set_tooltip_text("Show or hide details")
        self.toggle_button.connect("clicked", self._toggle_details)
        self.toggle_image = Gtk.Image.new_from_icon_name("pan-end-symbolic")
        self.toggle_button.set_child(self.toggle_image)
        self.header.append(self.toggle_button)

        self.model_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.model_box.set_hexpand(True)
        self.header.append(self.model_box)

        self.model_label = Gtk.Label(xalign=0)
        self.model_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.model_box.append(self.model_label)

        self.model_effort_label = Gtk.Label(xalign=0)
        self.model_effort_label.add_css_class("dim-label")
        self.model_box.append(self.model_effort_label)

        self.updated_label = Gtk.Label(xalign=1)
        self.updated_label.add_css_class("dim-label")
        self.header.append(self.updated_label)

        self.stacked_status_label = Gtk.Label(xalign=0)
        self.stacked_status_label.add_css_class("dim-label")
        self.summary_container.append(self.stacked_status_label)

        self.menu_button = Gtk.MenuButton()
        self.menu_button.add_css_class("flat")
        self.menu_button.set_tooltip_text("Menu")
        self.menu_button.set_child(Gtk.Image.new_from_icon_name("open-menu-symbolic"))
        self.menu_button.set_menu_model(self._build_menu_model())
        self.menu_button.set_halign(Gtk.Align.END)
        self.menu_button.set_valign(Gtk.Align.CENTER)
        self.menu_button.set_margin_end(6)
        self.summary_row.append(self.menu_button)

        self.usage_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.summary_container.append(self.usage_box)

        self.five_box = self._build_window_section("5h")
        self.week_box = self._build_window_section("Week")
        self.usage_box.append(self.five_box)
        self.usage_box.append(self.week_box)

        self.detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.detail_box.set_visible(False)
        self.detail_box.set_margin_top(4)
        self.root.append(self.detail_box)

        self.detail_scroller = Gtk.ScrolledWindow()
        self.detail_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.detail_scroller.set_propagate_natural_height(False)
        self.detail_scroller.set_vexpand(False)
        self.detail_scroller.set_hexpand(True)
        self.detail_scroller.set_min_content_height(92)
        self.detail_scroller.set_max_content_height(112)

        self.detail_label = Gtk.Label(xalign=0)
        self.detail_label.set_selectable(True)
        self.detail_label.set_wrap(True)
        self.detail_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.detail_label.add_css_class("dim-label")
        self.detail_scroller.set_child(self.detail_label)
        self.detail_box.append(self.detail_scroller)

        self.horizontal_grid = Gtk.Grid()
        self.horizontal_grid.set_column_spacing(24)
        self.horizontal_grid.set_row_spacing(6)
        self.horizontal_grid.set_margin_top(8)
        self.horizontal_grid.set_margin_bottom(8)
        self.horizontal_grid.set_margin_start(12)
        self.horizontal_grid.set_margin_end(12)
        self.horizontal_grid.set_halign(Gtk.Align.START)
        self.horizontal_grid.set_valign(Gtk.Align.CENTER)

        self.compact_toggle_button = Gtk.Button()
        self.compact_toggle_button.add_css_class("flat")
        self.compact_toggle_button.set_tooltip_text("Show or hide details")
        self.compact_toggle_button.set_valign(Gtk.Align.CENTER)
        self.compact_toggle_button.connect("clicked", self._toggle_details)
        self.compact_toggle_image = Gtk.Image.new_from_icon_name("pan-end-symbolic")
        self.compact_toggle_button.set_child(self.compact_toggle_image)

        self.compact_model_label = Gtk.Label(xalign=0)
        self._configure_compact_label(self.compact_model_label)

        self.compact_5h_title_label = Gtk.Label(label="5h", xalign=0)
        self._configure_compact_label(self.compact_5h_title_label)
        self.compact_5h_usage_label = Gtk.Label(xalign=0)
        self._configure_compact_label(self.compact_5h_usage_label, bold=True)
        self.compact_5h_reset_label = Gtk.Label(xalign=0)
        self._configure_compact_label(self.compact_5h_reset_label)

        self.compact_week_title_label = Gtk.Label(label="Week", xalign=0)
        self._configure_compact_label(self.compact_week_title_label)
        self.compact_week_usage_label = Gtk.Label(xalign=0)
        self._configure_compact_label(self.compact_week_usage_label, bold=True)
        self.compact_week_reset_label = Gtk.Label(xalign=0)
        self._configure_compact_label(self.compact_week_reset_label)

        self.horizontal_grid.attach(self.compact_toggle_button, 0, 0, 1, 1)
        self.horizontal_grid.attach(self.compact_model_label, 1, 0, 1, 1)
        self.horizontal_grid.attach(self.compact_5h_title_label, 2, 0, 1, 1)
        self.horizontal_grid.attach(self.compact_5h_usage_label, 3, 0, 1, 1)
        self.horizontal_grid.attach(self.compact_5h_reset_label, 3, 1, 1, 1)
        self.horizontal_grid.attach(self.compact_week_title_label, 4, 0, 1, 1)
        self.horizontal_grid.attach(self.compact_week_usage_label, 5, 0, 1, 1)
        self.horizontal_grid.attach(self.compact_week_reset_label, 5, 1, 1, 1)

        self.summary_container.append(self.horizontal_grid)

        self.connect("map", self._on_mapped)
        self._watch_system_theme()
        self.set_setting("theme", self.settings.get("theme", "system"), save=False)
        self._apply_layout()
        self.refresh()
        GLib.timeout_add_seconds(60, self._refresh_timer)
        GLib.timeout_add_seconds(30, self._clock_timer)

    def _configure_compact_label(self, label: Gtk.Label, *, bold: bool = False) -> None:
        label.set_xalign(0.0)
        label.set_wrap(False)
        label.set_single_line_mode(True)
        label.set_ellipsize(Pango.EllipsizeMode.NONE)
        label.set_hexpand(False)
        label.set_valign(Gtk.Align.CENTER)
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_weight_new(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL))
        label.set_attributes(attrs)

    def _build_window_section(self, title: str) -> Gtk.Box:
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        section.set_hexpand(self.settings.get("layout") != "stacked")

        title_label = Gtk.Label(label=title, xalign=0)
        section.append(title_label)

        usage_label = Gtk.Label(xalign=0)
        section.append(usage_label)

        reset_label = Gtk.Label(xalign=0)
        reset_label.add_css_class("dim-label")
        section.append(reset_label)

        if title == "5h":
            self.five_title_label = title_label
            self.five_usage_label = usage_label
            self.five_reset_label = reset_label
        else:
            self.week_title_label = title_label
            self.week_usage_label = usage_label
            self.week_reset_label = reset_label

        return section

    def _build_menu_model(self) -> Gio.Menu:
        menu = Gio.Menu()
        menu.append("Settings", "app.settings")
        menu.append("Minimize to taskbar", "app.minimize")
        menu.append("Refresh", "app.refresh")
        menu.append("Quit", "app.quit")
        return menu

    def _apply_layout(self) -> None:
        orientation = (
            Gtk.Orientation.VERTICAL
            if self.settings.get("layout") == "stacked"
            else Gtk.Orientation.HORIZONTAL
        )
        self.usage_box.set_orientation(orientation)
        if orientation == Gtk.Orientation.VERTICAL:
            self.header.set_visible(True)
            self.usage_box.set_visible(True)
            self.horizontal_grid.set_visible(False)
            self.detail_box.set_visible(self.details_visible)
            self.menu_button.set_valign(Gtk.Align.START)
            self.menu_button.set_margin_top(0)
            self.set_default_size(180, 230)
            self.set_size_request(180, -1)
            self.model_label.set_ellipsize(Pango.EllipsizeMode.NONE)
            self.header.set_hexpand(False)
            self.header.set_halign(Gtk.Align.START)
            self.model_box.set_hexpand(False)
            self.model_box.set_halign(Gtk.Align.START)
            self.usage_box.set_hexpand(False)
            self.usage_box.set_halign(Gtk.Align.START)
        else:
            self.header.set_visible(False)
            self.usage_box.set_visible(False)
            self.stacked_status_label.set_visible(False)
            self.horizontal_grid.set_visible(True)
            self.detail_box.set_visible(self.details_visible)
            self.menu_button.set_valign(Gtk.Align.CENTER)
            self.menu_button.set_margin_top(0)
            self.set_default_size(620, 90)
            self.set_size_request(-1, -1)
            self.root.set_spacing(6)

    def _watch_system_theme(self) -> None:
        try:
            self.system_theme_settings = Gio.Settings.new("org.gnome.desktop.interface")
            self.system_theme_settings.connect(
                "changed::color-scheme",
                self._on_system_theme_changed,
            )
        except GLib.Error:
            pass

        self.gtk_settings = Gtk.Settings.get_default()
        if self.gtk_settings is not None:
            self.gtk_settings.connect(
                "notify::gtk-application-prefer-dark-theme",
                self._on_system_theme_changed,
            )

    def _on_system_theme_changed(self, *_args: object) -> None:
        if self.settings.get("theme", "system") == "system":
            self._apply_theme()


    def _on_mapped(self, *_args: object) -> None:
        self._apply_keep_above()
        GLib.timeout_add(250, self._apply_keep_above)

    def _using_x11_surface(self) -> bool:
        if GdkX11 is None:
            return False
        display = Gdk.Display.get_default()
        surface = self.get_surface()
        return isinstance(display, GdkX11.X11Display) and isinstance(surface, GdkX11.X11Surface)

    def _restart_with_x11_backend(self) -> bool:
        os.environ["GDK_BACKEND"] = "x11"
        os.chdir(PROJECT_ROOT)
        os.execv(sys.executable, [sys.executable, "-m", "codex_usage_widget.gtk_app"])
        return GLib.SOURCE_REMOVE

    def _x11_display_surface(self) -> tuple[object, object] | None:
        if GdkX11 is None:
            return None
        display = Gdk.Display.get_default()
        surface = self.get_surface()
        if display is None or surface is None:
            return None
        if not isinstance(display, GdkX11.X11Display) or not isinstance(surface, GdkX11.X11Surface):
            return None
        return display, surface

    def _raise_keep_above_window(self) -> bool:
        if not self.settings.get("keep_above", False):
            self.keep_above_timer_id = 0
            return GLib.SOURCE_REMOVE
        handles = self._x11_display_surface()
        if handles is None:
            self.keep_above_timer_id = 0
            return GLib.SOURCE_REMOVE
        try:
            _raise_x11_window(*handles)
        except (OSError, TypeError, ValueError):
            self.keep_above_timer_id = 0
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _apply_keep_above(self) -> bool:
        handles = self._x11_display_surface()
        if handles is None:
            if self.settings.get("keep_above", False):
                print("Keep-above unavailable: window is not running on an X11 backend", file=sys.stderr)
            return GLib.SOURCE_REMOVE

        enabled = bool(self.settings.get("keep_above", False))
        try:
            _set_x11_keep_above(*handles, enabled)
        except (OSError, TypeError, ValueError) as error:
            print(f"Keep-above unavailable: {error}", file=sys.stderr)
            return GLib.SOURCE_REMOVE

        if enabled and self.keep_above_timer_id == 0:
            self.keep_above_timer_id = GLib.timeout_add_seconds(1, self._raise_keep_above_window)
        elif not enabled and self.keep_above_timer_id != 0:
            GLib.source_remove(self.keep_above_timer_id)
            self.keep_above_timer_id = 0
        return GLib.SOURCE_REMOVE

    def _apply_theme(self) -> None:
        style_manager = Adw.StyleManager.get_default()
        theme = str(self.settings.get("theme", "system"))
        style_manager.set_color_scheme(_theme_scheme(theme))

    def set_setting(self, key: str, value: object, *, save: bool = True) -> None:
        self.settings[key] = value
        if save:
            _save_settings(self.settings)
        if key == "autostart_enabled":
            _sync_autostart(bool(value))
        elif key == "keep_above":
            if value and os.environ.get("DISPLAY") and not self._using_x11_surface():
                GLib.idle_add(self._restart_with_x11_backend)
            else:
                self._apply_keep_above()
                GLib.timeout_add(250, self._apply_keep_above)
        elif key == "theme":
            self._apply_theme()
        elif key == "layout":
            self._apply_layout()
        self.update_labels()

    def open_settings(self) -> None:
        if self.settings_window is None:
            self.settings_window = SettingsWindow(self)
            self.settings_window.connect("close-request", self._on_settings_closed)
        self.settings_window.present()

    def _on_settings_closed(self, *_args) -> bool:
        self.settings_window = None
        return False

    def _open_settings(self, *_args) -> None:
        self.open_settings()

    def refresh(self) -> None:
        self.snapshot = load_usage()
        self.update_labels()

    def update_labels(self) -> None:
        now = datetime.now().astimezone()
        thread = self.snapshot.thread
        limits = self.snapshot.rate_limits

        model = thread.model or "unknown model"
        effort = f"({thread.reasoning_effort})" if thread.reasoning_effort else ""
        stacked = self.settings.get("layout") == "stacked"
        if stacked:
            self.model_label.set_text(model)
            self.model_effort_label.set_text(effort)
            self.model_effort_label.set_visible(bool(effort))
        else:
            self.model_label.set_text(f"{model} {effort}".strip())
            self.model_effort_label.set_visible(False)
        self.model_box.set_visible(bool(self.settings.get("show_model", True)))

        updated_text = f"Updated {_ago(limits.updated_at, now)}"
        self.updated_label.set_text(updated_text)
        self.updated_label.set_visible(bool(self.settings.get("show_updated", True)) and not stacked)
        self.stacked_status_label.set_text(updated_text)
        self.stacked_status_label.set_visible(bool(self.settings.get("show_updated", True)) and stacked)

        if stacked:
            self.compact_toggle_image.set_from_icon_name("pan-down-symbolic" if self.details_visible else "pan-end-symbolic")
            self._update_limit(limits.primary, self.five_usage_label, self.five_reset_label, now)
            self._update_limit(limits.secondary, self.week_usage_label, self.week_reset_label, now)
        else:
            self.compact_model_label.set_text(model)
            self.compact_model_label.set_visible(bool(self.settings.get("show_model", True)))
            self.compact_5h_title_label.set_visible(True)
            self.compact_5h_usage_label.set_visible(bool(self.settings.get("show_used", True) or self.settings.get("show_free", True)))
            self.compact_5h_reset_label.set_visible(bool(self.settings.get("show_countdown", True)))
            self.compact_week_title_label.set_visible(True)
            self.compact_week_usage_label.set_visible(bool(self.settings.get("show_used", True) or self.settings.get("show_free", True)))
            self.compact_week_reset_label.set_visible(bool(self.settings.get("show_countdown", True)))
            self.compact_5h_usage_label.set_text(self._compact_usage_text(limits.primary))
            self.compact_week_usage_label.set_text(self._compact_usage_text(limits.secondary))
            self.compact_5h_reset_label.set_text(self._compact_reset_text(limits.primary, now))
            self.compact_week_reset_label.set_text(self._compact_reset_text(limits.secondary, now))

        self._update_limit(limits.primary, self.five_usage_label, self.five_reset_label, now)
        self._update_limit(limits.secondary, self.week_usage_label, self.week_reset_label, now)
        self._update_detail_text()
        self.toggle_image.set_from_icon_name("pan-down-symbolic" if self.details_visible else "pan-end-symbolic")
        self.compact_toggle_image.set_from_icon_name("pan-down-symbolic" if self.details_visible else "pan-end-symbolic")

    def _update_limit(self, window: LimitWindow, usage: Gtk.Label, reset: Gtk.Label, now: datetime) -> None:
        parts: list[str] = []
        if not window.has_data:
            parts.append("waiting")
        elif window.used_percent is not None:
            free = 100 - window.used_percent
            if self.settings.get("show_used", True):
                parts.append(f"{window.used_percent}% used")
            if self.settings.get("show_free", True):
                parts.append(f"{free}% free")
        usage.set_text(" ".join(parts) if self.settings.get("layout") == "horizontal" else "\n".join(parts))
        usage.set_visible(bool(parts))
        for style_name in ("error", "warning"):
            usage.remove_css_class(style_name)
        usage_class = _usage_class(window)
        if usage_class:
            usage.add_css_class(usage_class)

        _, reset_text = _reset_text(window, now)
        reset.set_text(f"reset: {reset_text}" if window.has_data else reset_text)
        reset.set_visible(bool(self.settings.get("show_countdown", True)))

    def _compact_usage_text(self, window: LimitWindow) -> str:
        if not window.has_data:
            return "waiting"
        parts: list[str] = []
        if window.used_percent is not None:
            free = 100 - window.used_percent
            if self.settings.get("show_used", True):
                parts.append(f"{window.used_percent}% used")
            if self.settings.get("show_free", True):
                parts.append(f"{free}% free")
        return " ".join(parts)

    def _compact_reset_text(self, window: LimitWindow, now: datetime) -> str:
        _, reset_text = _reset_text(window, now)
        return f"reset: {reset_text}" if window.has_data else reset_text

    def _update_detail_text(self) -> None:
        limits = self.snapshot.rate_limits
        thread = self.snapshot.thread
        reset_at_5h = limits.primary.reset_at.strftime("%b %-d %-I:%M %p") if limits.primary.reset_at else "none"
        reset_at_week = limits.secondary.reset_at.strftime("%b %-d %-I:%M %p") if limits.secondary.reset_at else "none"
        thread_updated = thread.updated_at.strftime("%b %-d %-I:%M %p") if thread.updated_at else "none"
        tokens = f"{thread.tokens_used:,}" if thread.tokens_used is not None else "unknown"
        detail_lines = [
            f"Plan: {limits.plan_type or 'unknown'} | Allowed: {limits.allowed if limits.allowed is not None else 'n/a'}",
            f"5h reset: {reset_at_5h} | Weekly reset: {reset_at_week}",
            f"Thread updated: {thread_updated} | Tokens: {tokens}",
            f"CWD: {thread.cwd or 'unknown'}",
            f"Read: {self.snapshot.read_at.strftime('%-I:%M:%S %p')}",
        ]
        if self.snapshot.error:
            detail_lines.append(f"Error: {self.snapshot.error}")
        self.detail_label.set_text("\n".join(detail_lines))
        if self.settings.get("layout") == "stacked":
            self.detail_label.set_max_width_chars(24)
        else:
            self.detail_label.set_max_width_chars(0)

    def _toggle_details(self, *_args) -> None:
        if not self.details_visible:
            self.pre_expand_geometry = self._current_x11_geometry()
        self.details_visible = not self.details_visible
        self.detail_box.set_visible(self.details_visible)
        icon_name = "pan-down-symbolic" if self.details_visible else "pan-end-symbolic"
        self.toggle_image.set_from_icon_name(icon_name)
        self.compact_toggle_image.set_from_icon_name(icon_name)
        if not self.details_visible and self.pre_expand_geometry is not None:
            GLib.timeout_add(50, self._restore_pre_expand_position)

    def _current_x11_geometry(self) -> tuple[int, int, int, int] | None:
        handles = self._x11_display_surface()
        if handles is None:
            return None
        try:
            return _x11_window_geometry(handles[1])
        except (OSError, TypeError, ValueError):
            return None

    def _restore_pre_expand_position(self) -> bool:
        geometry = self.pre_expand_geometry
        self.pre_expand_geometry = None
        current = self._current_x11_geometry()
        handles = self._x11_display_surface()
        if geometry is None or current is None or handles is None:
            return GLib.SOURCE_REMOVE
        x, y, _width, height = geometry
        _current_x, _current_y, _current_width, current_height = current
        try:
            _move_x11_window(handles[1], x, y + height - current_height)
        except (OSError, TypeError, ValueError):
            pass
        return GLib.SOURCE_REMOVE

    def _refresh_timer(self) -> bool:
        self.refresh()
        return True

    def _clock_timer(self) -> bool:
        self.update_labels()
        return True


class UsageApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.window: UsageWindow | None = None

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        self._install_actions()
        self.set_accels_for_action("app.refresh", ["<Primary>r"])
        self.set_accels_for_action("app.quit", ["<Primary>q"])

    def do_activate(self) -> None:
        if Gdk.Display.get_default() is None:
            print(f"{APP_NAME} requires a graphical session.", file=sys.stderr)
            self.quit()
            return
        if self.window is None:
            self.window = UsageWindow(self)
        self.window.present()

    def _install_actions(self) -> None:
        refresh_action = Gio.SimpleAction.new("refresh", None)
        refresh_action.connect("activate", self._on_refresh)
        self.add_action(refresh_action)

        settings_action = Gio.SimpleAction.new("settings", None)
        settings_action.connect("activate", self._on_settings)
        self.add_action(settings_action)

        minimize_action = Gio.SimpleAction.new("minimize", None)
        minimize_action.connect("activate", self._on_minimize)
        self.add_action(minimize_action)

        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", self._on_quit)
        self.add_action(quit_action)

    def _on_refresh(self, *_args) -> None:
        if self.window is not None:
            self.window.refresh()

    def _on_settings(self, *_args) -> None:
        if self.window is not None:
            self.window.open_settings()

    def _on_minimize(self, *_args) -> None:
        if self.window is not None:
            self.window.minimize()

    def _on_quit(self, *_args) -> None:
        self.quit()


def _lock_instance() -> object | None:
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
    lock_path = runtime_dir / "codex-usage-monitor.lock"
    try:
        lock_file = lock_path.open("w", encoding="utf-8")
    except OSError:
        lock_path = Path("/tmp") / f"codex-usage-monitor-{os.getuid()}.lock"
        lock_file = lock_path.open("w", encoding="utf-8")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"{APP_NAME} is already running.", file=sys.stderr)
        return None
    return lock_file


def main() -> int:
    GLib.set_application_name(APP_NAME)
    GLib.set_prgname(APP_ID)

    lock = _lock_instance()
    if lock is None:
        return 0

    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        print(f"{APP_NAME} requires a graphical session.", file=sys.stderr)
        try:
            lock.close()
        except Exception:
            pass
        return 1

    if not Gtk.init_check():
        print(f"{APP_NAME} requires a graphical session.", file=sys.stderr)
        try:
            lock.close()
        except Exception:
            pass
        return 1

    if Gdk.Display.get_default() is None:
        print(f"{APP_NAME} requires a graphical session.", file=sys.stderr)
        try:
            lock.close()
        except Exception:
            pass
        return 1

    _install_user_desktop_files()
    settings = _load_settings()
    if bool(settings.get("autostart_enabled")):
        _sync_autostart(True)
    app = UsageApp()
    shutting_down = False

    def handle_shutdown(_signum: int, _frame: object) -> None:
        nonlocal shutting_down
        if shutting_down:
            return
        shutting_down = True
        GLib.idle_add(app.quit)

    signal.signal(signal.SIGTERM, handle_shutdown)
    signal.signal(signal.SIGINT, handle_shutdown)
    try:
        return app.run(sys.argv)
    finally:
        try:
            lock.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
