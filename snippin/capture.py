"""Adaptive screen capture backends for Ubuntu (Wayland PipeWire + X11 GDK)."""

from __future__ import annotations

import ctypes
import os
import random
import threading
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk
from PIL import Image

try:
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst

    Gst.init(None)
    HAS_GST = True
except Exception:
    Gst = None  # type: ignore[assignment]
    HAS_GST = False

PORTAL_BUS = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
SCREENCAST_IFACE = "org.freedesktop.portal.ScreenCast"
REQUEST_IFACE = "org.freedesktop.portal.Request"
SESSION_IFACE = "org.freedesktop.portal.Session"


def is_wayland_session() -> bool:
    session_type = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if session_type == "wayland":
        return True
    if session_type == "x11":
        return False
    return bool(os.environ.get("WAYLAND_DISPLAY"))


def get_cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    path = Path(base) / "snippin"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    path = Path(base) / "snippin"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_last_capture_path() -> Path:
    return get_cache_dir() / "last_capture.png"


def _token_file() -> Path:
    return get_config_dir() / "screencast_restore_token"


def load_restore_token() -> str | None:
    p = _token_file()
    if p.is_file():
        token = p.read_text(encoding="utf-8").strip()
        if token:
            return token
    return None


def save_restore_token(token: str | None) -> None:
    p = _token_file()
    if token:
        p.write_text(token.strip(), encoding="utf-8")
    elif p.exists():
        try:
            p.unlink()
        except OSError:
            pass


def send_notification(summary: str, body: str = "") -> None:
    """Send a lightweight desktop notification via freedesktop Notifications D-Bus."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            "org.freedesktop.Notifications",
            "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications",
            "Notify",
            GLib.Variant(
                "(susssasa{sv}i)",
                ("Snippin", 0, "snippin", summary, body, [], {}, 3000),
            ),
            None,
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
    except Exception:
        pass


def pixbuf_to_pil(pixbuf: GdkPixbuf.Pixbuf) -> Image.Image:
    width = pixbuf.get_width()
    height = pixbuf.get_height()
    rowstride = pixbuf.get_rowstride()
    has_alpha = pixbuf.get_has_alpha()
    mode = "RGBA" if has_alpha else "RGB"
    data = pixbuf.get_pixels()
    img = Image.frombytes(mode, (width, height), data, "raw", mode, rowstride)
    return img.convert("RGBA")


def pil_to_pixbuf(img: Image.Image) -> GdkPixbuf.Pixbuf:
    rgba = img.convert("RGBA")
    data = GLib.Bytes.new(rgba.tobytes())
    w, h = rgba.size
    return GdkPixbuf.Pixbuf.new_from_bytes(
        data,
        GdkPixbuf.Colorspace.RGB,
        True,
        8,
        w,
        h,
        w * 4,
    )


def copy_pil_to_clipboard(img: Image.Image) -> None:
    copy_pixbuf_to_clipboard(pil_to_pixbuf(img))


_HIDPI_FUNCS: tuple[ctypes.CDLL, ctypes.CDLL, ctypes.CDLL] | None | bool = None


def _load_hidpi_funcs():
    global _HIDPI_FUNCS
    if _HIDPI_FUNCS is not None:
        return _HIDPI_FUNCS if _HIDPI_FUNCS is not False else None
    try:
        libgdk = ctypes.CDLL("libgdk-3.so.0")
        libgtk = ctypes.CDLL("libgtk-3.so.0")
        libcairo = ctypes.CDLL("libcairo.so.2")

        libgdk.gdk_cairo_surface_create_from_pixbuf.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
        ]
        libgdk.gdk_cairo_surface_create_from_pixbuf.restype = ctypes.c_void_p
        libgtk.gtk_image_set_from_surface.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        libgtk.gtk_image_set_from_surface.restype = None
        libcairo.cairo_surface_destroy.argtypes = [ctypes.c_void_p]
        libcairo.cairo_surface_destroy.restype = None

        _HIDPI_FUNCS = (libgdk, libgtk, libcairo)
        return _HIDPI_FUNCS
    except Exception:
        _HIDPI_FUNCS = False
        return None


def set_gtk_image_hidpi(
    image_widget: Gtk.Image,
    pil_img: Image.Image,
    scale_factor: int = 1,
) -> None:
    """Render pil_img onto Gtk.Image at native physical resolution on HiDPI screens."""
    pixbuf = pil_to_pixbuf(pil_img)
    if scale_factor > 1:
        funcs = _load_hidpi_funcs()
        if funcs is not None:
            libgdk, libgtk, libcairo = funcs
            surf = libgdk.gdk_cairo_surface_create_from_pixbuf(
                hash(pixbuf),
                int(scale_factor),
                None,
            )
            if surf:
                try:
                    libgtk.gtk_image_set_from_surface(hash(image_widget), surf)
                    return
                finally:
                    libcairo.cairo_surface_destroy(surf)
    image_widget.set_from_pixbuf(pixbuf)


def copy_pixbuf_to_clipboard(pixbuf: GdkPixbuf.Pixbuf) -> None:
    clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    clipboard.set_image(pixbuf)
    clipboard.store()


def get_clipboard_pil() -> Image.Image | None:
    clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    pb = clipboard.wait_for_image()
    if pb is None:
        return None
    return pixbuf_to_pil(pb)


def _capture_x11_monitor() -> Image.Image:
    """Instant zero-dialog screenshot of the active monitor on pure X11 sessions."""
    root = Gdk.get_default_root_window()
    if root is None:
        raise RuntimeError("No X11 root window available.")

    display = Gdk.Display.get_default()
    monitor = None
    if display is not None:
        seat = display.get_default_seat()
        if seat is not None:
            pointer = seat.get_pointer()
            if pointer is not None:
                _screen, px, py = pointer.get_position()
                monitor = display.get_monitor_at_point(px, py)
        if monitor is None:
            monitor = display.get_primary_monitor() or display.get_monitor(0)

    if monitor is not None:
        geo = monitor.get_geometry()
        pb = Gdk.pixbuf_get_from_window(root, geo.x, geo.y, geo.width, geo.height)
    else:
        pb = Gdk.pixbuf_get_from_window(root, 0, 0, root.get_width(), root.get_height())

    if pb is None:
        raise RuntimeError("Gdk.pixbuf_get_from_window returned None.")
    return pixbuf_to_pil(pb)


def _grab_pipewire_frame(pw_fd: int, node_id: int, timeout_sec: float = 4.0) -> Image.Image:
    """Pull a single RGBA frame from a PipeWire video stream via GStreamer."""
    if not HAS_GST or Gst is None:
        raise RuntimeError("GStreamer (gir1.2-gstreamer-1.0) is not installed.")

    pipeline_desc = (
        f"pipewiresrc fd={pw_fd} path={node_id} do-timestamp=true "
        f"keepalive-time=1000 resend-last=true ! "
        f"videoconvert ! video/x-raw,format=RGBA ! "
        f"appsink name=sink max-buffers=1 drop=true"
    )
    pipeline = Gst.parse_launch(pipeline_desc)
    sink = pipeline.get_by_name("sink")
    if sink is None:
        pipeline.set_state(Gst.State.NULL)
        raise RuntimeError("Failed to create GStreamer appsink.")

    try:
        ret = pipeline.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            raise RuntimeError("Failed to start PipeWire GStreamer pipeline.")

        sample = sink.emit("try-pull-sample", int(timeout_sec * Gst.SECOND))
        if sample is None:
            raise RuntimeError("Timed out waiting for screen frame from PipeWire.")

        caps = sample.get_caps()
        struct = caps.get_structure(0)
        width = struct.get_value("width")
        height = struct.get_value("height")

        buf = sample.get_buffer()
        ok, map_info = buf.map(Gst.MapFlags.READ)
        if not ok:
            raise RuntimeError("Failed to map GStreamer buffer.")
        try:
            raw = bytes(map_info.data)
        finally:
            buf.unmap(map_info)

        expected = width * height * 4
        if len(raw) == expected:
            img = Image.frombytes("RGBA", (width, height), raw)
        else:
            stride = len(raw) // height
            img = Image.frombytes("RGBA", (width, height), raw, "raw", "RGBA", stride)
        return img
    finally:
        pipeline.set_state(Gst.State.NULL)


class _ScreenCastCapture:
    """One-shot ScreenCast portal session with persistent restore_token support."""

    def __init__(
        self,
        on_success: Callable[[Image.Image], None],
        on_error: Callable[[str | None], None],
    ) -> None:
        self._on_success = on_success
        self._on_error = on_error
        self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._sender = self._bus.get_unique_name().lstrip(":").replace(".", "_")
        self._session_handle: str | None = None
        self._pw_fd: int | None = None
        self._finished = False

    def start(self) -> None:
        session_token = f"snippin_sess_{random.randint(100000, 999999)}"
        self._call_request(
            "CreateSession",
            GLib.Variant(
                "(a{sv})",
                (
                    {
                        "handle_token": GLib.Variant("s", self._new_token()),
                        "session_handle_token": GLib.Variant("s", session_token),
                    },
                ),
            ),
            self._on_session_created,
        )

    def _new_token(self) -> str:
        return f"snippin_req_{random.randint(100000, 999999)}"

    def _call_request(
        self,
        method: str,
        params: GLib.Variant,
        callback: Callable[[int, dict], None],
    ) -> None:
        n_children = params.n_children()
        opts = params.get_child_value(n_children - 1).unpack()
        handle_token = opts["handle_token"]
        request_path = f"/org/freedesktop/portal/desktop/request/{self._sender}/{handle_token}"

        sub_holder: list[int] = []

        def on_signal(_conn, _sender, _obj, _iface, _sig, sig_params) -> None:
            if sub_holder:
                self._bus.signal_unsubscribe(sub_holder[0])
                sub_holder.clear()
            code, results = sig_params.unpack()
            callback(code, results)

        sub_id = self._bus.signal_subscribe(
            PORTAL_BUS,
            REQUEST_IFACE,
            "Response",
            request_path,
            None,
            Gio.DBusSignalFlags.NO_MATCH_RULE,
            on_signal,
        )
        sub_holder.append(sub_id)

        try:
            self._bus.call_sync(
                PORTAL_BUS,
                PORTAL_PATH,
                SCREENCAST_IFACE,
                method,
                params,
                None,
                Gio.DBusCallFlags.NONE,
                -1,
                None,
            )
        except Exception as exc:
            if sub_holder:
                self._bus.signal_unsubscribe(sub_holder[0])
                sub_holder.clear()
            self._fail(f"ScreenCast.{method} failed: {exc}")

    def _on_session_created(self, code: int, results: dict) -> None:
        if code != 0:
            self._fail(None if code == 1 else f"CreateSession failed (code={code})")
            return
        self._session_handle = results.get("session_handle")
        if not self._session_handle:
            self._fail("CreateSession did not return session_handle.")
            return

        opts: dict[str, GLib.Variant] = {
            "handle_token": GLib.Variant("s", self._new_token()),
            "types": GLib.Variant("u", 1),  # 1 = MONITOR
            "multiple": GLib.Variant("b", False),
            "cursor_mode": GLib.Variant("u", 1),  # 1 = Hidden
            "persist_mode": GLib.Variant("u", 2),  # 2 = Persist until explicitly revoked
        }
        saved_token = load_restore_token()
        if saved_token:
            opts["restore_token"] = GLib.Variant("s", saved_token)

        self._call_request(
            "SelectSources",
            GLib.Variant("(oa{sv})", (self._session_handle, opts)),
            self._on_sources_selected,
        )

    def _on_sources_selected(self, code: int, _results: dict) -> None:
        if code != 0:
            self._fail(None if code == 1 else f"SelectSources failed (code={code})")
            return

        self._call_request(
            "Start",
            GLib.Variant(
                "(osa{sv})",
                (
                    self._session_handle,
                    "",
                    {"handle_token": GLib.Variant("s", self._new_token())},
                ),
            ),
            self._on_started,
        )

    def _on_started(self, code: int, results: dict) -> None:
        if code != 0:
            self._fail(None if code == 1 else f"ScreenCast.Start failed (code={code})")
            return

        new_token = results.get("restore_token")
        if isinstance(new_token, str) and new_token:
            save_restore_token(new_token)

        streams = results.get("streams") or []
        if not streams:
            self._fail("ScreenCast.Start returned no streams.")
            return

        node_id = int(streams[0][0])

        try:
            ret, out_fd_list = self._bus.call_with_unix_fd_list_sync(
                PORTAL_BUS,
                PORTAL_PATH,
                SCREENCAST_IFACE,
                "OpenPipeWireRemote",
                GLib.Variant("(oa{sv})", (self._session_handle, {})),
                None,
                Gio.DBusCallFlags.NONE,
                -1,
                None,
                None,
            )
            fd_index = ret.unpack()[0]
            if out_fd_list is None:
                raise RuntimeError("OpenPipeWireRemote did not return an FD list.")
            self._pw_fd = out_fd_list.get(fd_index)
        except Exception as exc:
            self._fail(f"OpenPipeWireRemote failed: {exc}")
            return

        pw_fd = self._pw_fd

        def worker() -> None:
            try:
                img = _grab_pipewire_frame(pw_fd, node_id)
            except Exception as exc:
                GLib.idle_add(self._fail, f"Frame grab failed: {exc}")
                return
            GLib.idle_add(self._succeed, img)

        threading.Thread(target=worker, daemon=True).start()

    def _cleanup(self) -> None:
        if self._pw_fd is not None:
            try:
                os.close(self._pw_fd)
            except OSError:
                pass
            self._pw_fd = None

        if self._session_handle:
            try:
                self._bus.call_sync(
                    PORTAL_BUS,
                    self._session_handle,
                    SESSION_IFACE,
                    "Close",
                    None,
                    None,
                    Gio.DBusCallFlags.NONE,
                    -1,
                    None,
                )
            except Exception:
                pass
            self._session_handle = None

    def _succeed(self, img: Image.Image) -> None:
        if self._finished:
            return
        self._finished = True
        self._cleanup()
        self._on_success(img)

    def _fail(self, message: str | None) -> None:
        if self._finished:
            return
        self._finished = True
        self._cleanup()
        self._on_error(message)


def capture_fullscreen(
    on_success: Callable[[Image.Image], None],
    on_error: Callable[[str | None], None],
) -> None:
    """Capture a full-screen frame adaptively for both Wayland and X11 sessions."""
    if not is_wayland_session():
        try:
            img = _capture_x11_monitor()
        except Exception as exc:
            on_error(f"X11 capture failed: {exc}")
            return
        GLib.idle_add(on_success, img)
        return

    if not HAS_GST:
        on_error("缺少 GStreamer 依赖 (gir1.2-gstreamer-1.0 / gstreamer1.0-pipewire)")
        return

    runner = _ScreenCastCapture(on_success=on_success, on_error=on_error)
    runner.start()
