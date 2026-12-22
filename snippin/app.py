"""Single-instance GTK3 application for snippin."""

from __future__ import annotations

import sys

import gi

gi.require_version("Gtk", "3.0")

from gi.repository import Gio, Gtk
from PIL import Image

from . import APP_ID
from .annotations import Annotation, draw_annotation
from .capture import (
    capture_fullscreen,
    copy_pil_to_clipboard,
    get_clipboard_pil,
    get_last_capture_path,
    send_notification,
)
from .overlay import OverlayWindow
from .pin_window import PinWindow
from PIL import ImageDraw


class SnippinApp(Gtk.Application):
    """Background single-instance daemon handling capture and pin commands."""

    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
        )
        self._held = False
        self._capturing = False
        self._overlay: OverlayWindow | None = None
        self._last_img: Image.Image | None = None
        self._last_scale: float | None = None
        self._last_pos: tuple[int, int] | None = None
        self._pins: list[PinWindow] = []

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        if not self._held:
            self.hold()
            self._held = True

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        args = command_line.get_arguments()[1:]
        cmd = args[0] if args else "daemon"

        if cmd == "capture":
            self._handle_capture()
        elif cmd == "pin":
            self._handle_pin()
        elif cmd == "quit":
            self._handle_quit()
        elif cmd == "daemon":
            pass
        else:
            command_line.printerr(f"Unknown command: {cmd}\n")
            return 1
        return 0

    def _store_capture(
        self,
        img: Image.Image,
        logical_scale: float | None,
        pos: tuple[int, int] | None,
    ) -> None:
        self._last_img = img
        self._last_scale = logical_scale
        self._last_pos = pos
        try:
            img.save(str(get_last_capture_path()), format="PNG")
        except Exception as exc:
            print(f"[snippin] Warning: failed to cache screenshot: {exc}", file=sys.stderr)
        copy_pil_to_clipboard(img)

    def _handle_capture(self) -> None:
        if self._overlay is not None:
            self._overlay.present()
            return
        if self._capturing:
            return
        self._capturing = True

        def on_success(full_img: Image.Image) -> None:
            self._capturing = False

            def on_copy(
                cropped: Image.Image,
                logical_scale: float,
                pos: tuple[int, int] | None,
            ) -> None:
                self._overlay = None
                self._store_capture(cropped, logical_scale, pos)

            def on_pin(
                cropped: Image.Image,
                logical_scale: float,
                pos: tuple[int, int] | None,
                annotations: list[Annotation],
            ) -> None:
                self._overlay = None
                # Store flattened version in clipboard/cache, while keeping editable vectors on PinWindow
                flattened = cropped.copy()
                if annotations:
                    draw = ImageDraw.Draw(flattened)
                    for ann in annotations:
                        draw_annotation(draw, ann, scale=1.0)
                self._store_capture(flattened, logical_scale, pos)
                self._spawn_pin(cropped, logical_scale, pos, annotations)

            def on_cancel() -> None:
                self._overlay = None

            self._overlay = OverlayWindow(
                full_img=full_img,
                on_copy=on_copy,
                on_pin=on_pin,
                on_cancel=on_cancel,
            )

        def on_error(err: str | None) -> None:
            self._capturing = False
            if err:
                print(f"[snippin] {err}", file=sys.stderr)
                send_notification("Snippin 截图失败", err)

        capture_fullscreen(on_success=on_success, on_error=on_error)

    def _spawn_pin(
        self,
        img: Image.Image,
        scale: float | None = None,
        pos: tuple[int, int] | None = None,
        annotations: list[Annotation] | None = None,
    ) -> None:
        def on_pin_destroy(win: PinWindow) -> None:
            if win in self._pins:
                self._pins.remove(win)

        win = PinWindow(
            image=img,
            initial_scale=scale,
            initial_pos=pos,
            initial_annotations=annotations,
            on_destroy_cb=on_pin_destroy,
        )
        self._pins.append(win)

    def _resolve_pin_source(self) -> tuple[Image.Image | None, float | None, tuple[int, int] | None]:
        clip_img = get_clipboard_pil()
        if clip_img is not None:
            # If clipboard still holds our latest screenshot, preserve HiDPI scale & position
            if self._last_img is not None and clip_img.size == self._last_img.size:
                return self._last_img, self._last_scale, self._last_pos
            return clip_img, self._last_scale, None

        if self._last_img is not None:
            return self._last_img, self._last_scale, self._last_pos

        cache_path = get_last_capture_path()
        if cache_path.is_file():
            try:
                return Image.open(cache_path).convert("RGBA"), None, None
            except Exception:
                return None, None, None
        return None, None, None

    def _handle_pin(self) -> None:
        # If the user presses global F3 while actively selecting a region, pin it directly!
        if self._overlay is not None:
            if self._overlay.confirm_pin():
                return

        img, scale, pos = self._resolve_pin_source()
        if img is None:
            print("[snippin] No screenshot or clipboard image available to pin.", file=sys.stderr)
            send_notification("Snippin", "暂无可悬停的图片，请先按 F1 截图。")
            return
        self._spawn_pin(img, scale=scale, pos=pos)

    def _handle_quit(self) -> None:
        if self._overlay is not None:
            self._overlay.cancel()
            self._overlay = None
        for win in list(self._pins):
            win.destroy()
        self._pins.clear()
        if self._held:
            self.release()
            self._held = False
        self.quit()
