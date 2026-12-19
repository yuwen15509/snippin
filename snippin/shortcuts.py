"""Manage GNOME global custom keybindings (F1 capture, F3 pin) via Gio.Settings."""

from __future__ import annotations

from pathlib import Path

from gi.repository import Gio

from .capture import get_config_dir

MEDIA_KEYS_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM_KB_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
BASE_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings"

CAPTURE_PATH = f"{BASE_PATH}/snippin-capture/"
PIN_PATH = f"{BASE_PATH}/snippin-pin/"


def has_gnome_keybindings() -> bool:
    source = Gio.SettingsSchemaSource.get_default()
    if source is None:
        return False
    return (
        source.lookup(MEDIA_KEYS_SCHEMA, True) is not None
        and source.lookup(CUSTOM_KB_SCHEMA, True) is not None
    )


def _init_marker() -> Path:
    return get_config_dir() / "shortcuts_initialized"


def install_shortcuts(
    executable_path: str,
    capture_binding: str = "F1",
    pin_binding: str = "F3",
) -> bool:
    """Register F1 (capture) and F3 (pin) in GNOME custom keybindings."""
    if not has_gnome_keybindings():
        return False

    media = Gio.Settings.new(MEDIA_KEYS_SCHEMA)
    existing = list(media.get_strv("custom-keybindings"))

    entries = [
        (CAPTURE_PATH, "Snippin 截图", f"{executable_path} capture", capture_binding),
        (PIN_PATH, "Snippin 悬停贴图", f"{executable_path} pin", pin_binding),
    ]

    for path, name, command, binding in entries:
        kb = Gio.Settings.new_with_path(CUSTOM_KB_SCHEMA, path)
        kb.set_string("name", name)
        kb.set_string("command", command)
        kb.set_string("binding", binding)
        if path not in existing:
            existing.append(path)

    media.set_strv("custom-keybindings", existing)
    Gio.Settings.sync()
    _init_marker().write_text("1\n", encoding="utf-8")
    return True


def ensure_default_shortcuts(executable_path: str) -> bool:
    """Bind default F1/F3 on first run, or refresh command path if already registered."""
    if not has_gnome_keybindings():
        return False

    current = show_shortcuts()
    if current:
        # Preserve the user's bindings, but refresh executable path if moved (e.g. deb install)
        cap_bind = current.get("capture", {}).get("binding") or "F1"
        pin_bind = current.get("pin", {}).get("binding") or "F3"
        expected_cap = f"{executable_path} capture"
        expected_pin = f"{executable_path} pin"
        if (
            current.get("capture", {}).get("command") != expected_cap
            or current.get("pin", {}).get("command") != expected_pin
        ):
            install_shortcuts(executable_path, capture_binding=cap_bind, pin_binding=pin_bind)
        return True

    # Only auto-install once so manual uninstall-shortcuts is respected
    if _init_marker().is_file():
        return False

    return install_shortcuts(executable_path, capture_binding="F1", pin_binding="F3")


def uninstall_shortcuts() -> bool:
    """Remove snippin keybindings from GNOME custom keybindings."""
    if not has_gnome_keybindings():
        return False

    media = Gio.Settings.new(MEDIA_KEYS_SCHEMA)
    existing = list(media.get_strv("custom-keybindings"))
    updated = [p for p in existing if p not in (CAPTURE_PATH, PIN_PATH)]
    media.set_strv("custom-keybindings", updated)

    for path in (CAPTURE_PATH, PIN_PATH):
        kb = Gio.Settings.new_with_path(CUSTOM_KB_SCHEMA, path)
        kb.reset("name")
        kb.reset("command")
        kb.reset("binding")

    Gio.Settings.sync()
    # Keep marker so autostart doesn't immediately re-add removed shortcuts
    _init_marker().write_text("uninstalled\n", encoding="utf-8")
    return True


def show_shortcuts() -> dict[str, dict[str, str]]:
    """Return currently registered snippin keybindings."""
    if not has_gnome_keybindings():
        return {}
    media = Gio.Settings.new(MEDIA_KEYS_SCHEMA)
    existing = set(media.get_strv("custom-keybindings"))
    result: dict[str, dict[str, str]] = {}
    for label, path in (("capture", CAPTURE_PATH), ("pin", PIN_PATH)):
        if path in existing:
            kb = Gio.Settings.new_with_path(CUSTOM_KB_SCHEMA, path)
            result[label] = {
                "name": kb.get_string("name"),
                "binding": kb.get_string("binding"),
                "command": kb.get_string("command"),
            }
    return result
