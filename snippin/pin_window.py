"""Always-on-top floating pin window with native HiDPI rendering and freehand drawing."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, GLib, Gtk
from PIL import Image, ImageDraw

from .capture import copy_pil_to_clipboard, set_gtk_image_hidpi

BRUSH_COLORS: list[tuple[str, tuple[int, int, int, int]]] = [
    ("红色", (242, 51, 51, 255)),
    ("黄色", (250, 204, 25, 255)),
    ("绿色", (46, 199, 89, 255)),
    ("蓝色", (46, 133, 245, 255)),
    ("黑色", (25, 25, 25, 255)),
    ("白色", (250, 250, 250, 255)),
]

BRUSH_WIDTHS: list[tuple[str, float]] = [
    ("细", 2.5),
    ("中", 4.5),
    ("粗", 8.5),
]


@dataclass
class Stroke:
    color: tuple[int, int, int, int]
    width: float
    points: list[tuple[float, float]] = field(default_factory=list)


def _default_pictures_dir() -> str:
    home = Path.home()
    for name in ("图片", "Pictures"):
        candidate = home / name
        if candidate.is_dir():
            return str(candidate)
    return str(home)


def _draw_segment(
    draw: ImageDraw.ImageDraw,
    p1: tuple[float, float],
    p2: tuple[float, float],
    color: tuple[int, int, int, int],
    width: float,
) -> None:
    w_int = max(1, int(round(width)))
    r = width / 2.0
    draw.line([p1, p2], fill=color, width=w_int)
    if r >= 1.0:
        x1, y1 = p1
        x2, y2 = p2
        draw.ellipse((x1 - r, y1 - r, x1 + r, y1 + r), fill=color)
        draw.ellipse((x2 - r, y2 - r, x2 + r, y2 + r), fill=color)


def _draw_stroke(
    draw: ImageDraw.ImageDraw,
    stroke: Stroke,
    scale: float = 1.0,
) -> None:
    if not stroke.points:
        return
    width = max(1.0, stroke.width * scale)
    pts = [(x * scale, y * scale) for x, y in stroke.points]
    if len(pts) == 1:
        r = max(1.0, width / 2.0)
        x, y = pts[0]
        draw.ellipse((x - r, y - r, x + r, y + r), fill=stroke.color)
        return
    for i in range(len(pts) - 1):
        _draw_segment(draw, pts[i], pts[i + 1], stroke.color, width)


class PinWindow(Gtk.Window):
    """Floating frameless always-on-top window displaying a pinned screenshot at native HiDPI."""

    BORDER_PX = 2

    def __init__(
        self,
        image: Image.Image,
        initial_scale: float | None = None,
        initial_pos: tuple[int, int] | None = None,
        on_destroy_cb: Callable[["PinWindow"], None] | None = None,
    ) -> None:
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self._orig_img = image.convert("RGBA")
        self._img_w, self._img_h = self._orig_img.size
        self._on_destroy_cb = on_destroy_cb
        self._scale_factor = self._detect_scale_factor(initial_pos)

        self._base_scale = self._compute_initial_scale(initial_scale)
        self._scale = self._base_scale
        self._opacity = 1.0
        self._drawing_mode = False
        self._brush_color = BRUSH_COLORS[0][1]
        self._brush_width_logical = BRUSH_WIDTHS[1][1]
        self._strokes: list[Stroke] = []
        self._active_stroke: Stroke | None = None
        self._flush_pending = False
        self._destroyed = False

        self._dragging = False
        self._drag_start_root = (0.0, 0.0)
        self._drag_start_win = (0, 0)
        self._context_menu: Gtk.Menu | None = None

        self._display_img: Image.Image | None = None
        self._display_draw: ImageDraw.ImageDraw | None = None
        self._css_provider = Gtk.CssProvider()

        self._setup_window(initial_pos)
        self._setup_widgets()
        self._update_border_style()
        self._rerender_display()

        self.connect("key-press-event", self._on_key_press)
        self.connect("destroy", self._on_window_destroy)

        self.show_all()
        if initial_pos is not None:
            self.move(
                max(0, initial_pos[0] - self.BORDER_PX),
                max(0, initial_pos[1] - self.BORDER_PX),
            )
        self.set_keep_above(True)
        self._update_cursor()
        self.present()

    def _detect_scale_factor(self, initial_pos: tuple[int, int] | None = None) -> int:
        display = Gdk.Display.get_default()
        if display is not None:
            monitor = None
            if initial_pos is not None:
                monitor = display.get_monitor_at_point(initial_pos[0], initial_pos[1])
            else:
                seat = display.get_default_seat()
                if seat is not None:
                    pointer = seat.get_pointer()
                    if pointer is not None:
                        _scr, px, py = pointer.get_position()
                        monitor = display.get_monitor_at_point(px, py)
            if monitor is None:
                monitor = display.get_primary_monitor() or display.get_monitor(0)
            if monitor is not None:
                return max(1, int(monitor.get_scale_factor()))
        return 1

    def _compute_initial_scale(self, hint: float | None) -> float:
        default_scale = 1.0 / float(self._scale_factor)
        scale = hint if (hint is not None and 0.1 <= hint <= 4.0) else default_scale
        display = Gdk.Display.get_default()
        if display is not None:
            monitor = display.get_primary_monitor() or display.get_monitor(0)
            if monitor is not None:
                geo = monitor.get_geometry()
                max_w = geo.width * 0.85
                max_h = geo.height * 0.85
                if self._img_w * scale > max_w or self._img_h * scale > max_h:
                    scale = max(0.15, min(max_w / self._img_w, max_h / self._img_h))
        return scale

    def _setup_window(self, initial_pos: tuple[int, int] | None) -> None:
        self.set_title("Snippin Pin")
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_accept_focus(True)
        if initial_pos is None:
            self.set_position(Gtk.WindowPosition.MOUSE)

    def _setup_widgets(self) -> None:
        self._frame = Gtk.EventBox()
        self._frame.set_name("snippin-frame")
        self._frame.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.SCROLL_MASK
        )
        self._frame.connect("button-press-event", self._on_button_press)
        self._frame.connect("button-release-event", self._on_button_release)
        self._frame.connect("motion-notify-event", self._on_motion)
        self._frame.connect("scroll-event", self._on_scroll)

        self._image_widget = Gtk.Image()
        self._frame.add(self._image_widget)
        self.add(self._frame)

        ctx = self._frame.get_style_context()
        ctx.add_provider(self._css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def _update_border_style(self) -> None:
        color = "#f25926" if self._drawing_mode else "#3898ff"
        css = (
            f"#snippin-frame {{ "
            f"background-color: {color}; "
            f"padding: {self.BORDER_PX}px; "
            f"}}"
        )
        self._css_provider.load_from_data(css.encode("utf-8"))

    def _update_cursor(self) -> None:
        gdk_win = self._frame.get_window()
        if gdk_win is None:
            return
        display = gdk_win.get_display()
        if self._drawing_mode:
            cursor_name = "crosshair"
        elif self._dragging:
            cursor_name = "grabbing"
        else:
            cursor_name = "grab"
        cursor = Gdk.Cursor.new_from_name(display, cursor_name)
        gdk_win.set_cursor(cursor)

    def _phys_scale(self) -> float:
        return self._scale * self._scale_factor

    def _rerender_display(self) -> None:
        disp_w = max(40, int(round(self._img_w * self._scale)))
        disp_h = max(40, int(round(self._img_h * self._scale)))
        phys_w = disp_w * self._scale_factor
        phys_h = disp_h * self._scale_factor

        # At 1:1 HiDPI scale (e.g. 0.5 * 2 == 1.0), reuse the exact full-res original pixels!
        if abs(phys_w - self._img_w) <= 1 and abs(phys_h - self._img_h) <= 1:
            img = self._orig_img.copy()
            stroke_scale = 1.0
        else:
            img = self._orig_img.resize((phys_w, phys_h), Image.Resampling.LANCZOS)
            stroke_scale = phys_w / float(self._img_w)

        draw = ImageDraw.Draw(img)
        for stroke in self._strokes:
            _draw_stroke(draw, stroke, scale=stroke_scale)

        self._display_img = img
        self._display_draw = draw
        set_gtk_image_hidpi(self._image_widget, img, self._scale_factor)
        self.resize(disp_w + self.BORDER_PX * 2, disp_h + self.BORDER_PX * 2)

    def _widget_to_image(self, x: float, y: float) -> tuple[float, float]:
        ix = (x - self.BORDER_PX) / self._scale
        iy = (y - self.BORDER_PX) / self._scale
        ix = max(0.0, min(float(self._img_w), ix))
        iy = max(0.0, min(float(self._img_h), iy))
        return (ix, iy)

    def _on_button_press(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.button == 3:
            self._dragging = False
            self._active_stroke = None
            self._show_context_menu(event)
            return True

        if event.button == 1:
            if self._drawing_mode:
                pt = self._widget_to_image(event.x, event.y)
                img_width = self._brush_width_logical / max(0.2, self._scale)
                stroke = Stroke(
                    color=self._brush_color,
                    width=img_width,
                    points=[pt],
                )
                self._strokes.append(stroke)
                self._active_stroke = stroke
                if self._display_draw is not None and self._display_img is not None:
                    stroke_scale = self._display_img.width / float(self._img_w)
                    _draw_stroke(self._display_draw, stroke, scale=stroke_scale)
                    set_gtk_image_hidpi(self._image_widget, self._display_img, self._scale_factor)
                return True
            else:
                self._dragging = True
                self._drag_start_root = (event.x_root, event.y_root)
                self._drag_start_win = self.get_position()
                self._update_cursor()
                return True
        return False

    def _schedule_flush(self) -> None:
        if self._flush_pending:
            return
        self._flush_pending = True

        def _do() -> bool:
            self._flush_pending = False
            if not self._destroyed and self._display_img is not None:
                set_gtk_image_hidpi(self._image_widget, self._display_img, self._scale_factor)
            return False

        GLib.idle_add(_do)

    def _on_motion(self, _widget: Gtk.Widget, event: Gdk.EventMotion) -> bool:
        if self._drawing_mode and self._active_stroke is not None:
            pt = self._widget_to_image(event.x, event.y)
            last = self._active_stroke.points[-1]
            if (pt[0] - last[0]) ** 2 + (pt[1] - last[1]) ** 2 >= 0.5:
                self._active_stroke.points.append(pt)
                if self._display_draw is not None and self._display_img is not None:
                    s = self._display_img.width / float(self._img_w)
                    p1 = (last[0] * s, last[1] * s)
                    p2 = (pt[0] * s, pt[1] * s)
                    w = max(1.0, self._active_stroke.width * s)
                    _draw_segment(self._display_draw, p1, p2, self._active_stroke.color, w)
                    self._schedule_flush()
            return True

        if self._dragging:
            dx = int(round(event.x_root - self._drag_start_root[0]))
            dy = int(round(event.y_root - self._drag_start_root[1]))
            self.move(self._drag_start_win[0] + dx, self._drag_start_win[1] + dy)
            return True

        return False

    def _on_button_release(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.button == 1:
            if self._active_stroke is not None:
                self._active_stroke = None
                return True
            if self._dragging:
                self._dragging = False
                self._update_cursor()
                return True
        return False

    def _on_scroll(self, _widget: Gtk.Widget, event: Gdk.EventScroll) -> bool:
        if event.direction == Gdk.ScrollDirection.UP:
            delta = 1
        elif event.direction == Gdk.ScrollDirection.DOWN:
            delta = -1
        else:
            return False

        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        if ctrl:
            self._opacity = max(0.25, min(1.0, self._opacity + delta * 0.08))
            self.set_opacity(self._opacity)
        else:
            factor = 1.1 if delta > 0 else (1.0 / 1.1)
            new_scale = max(0.15, min(4.0, self._scale * factor))
            if abs(new_scale - self._scale) > 1e-4:
                self._scale = new_scale
                self._rerender_display()
        return True

    def _on_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        keyval = event.keyval
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)

        if keyval == Gdk.KEY_Escape:
            if self._drawing_mode:
                self.set_drawing_mode(False)
            else:
                self.destroy()
            return True

        if ctrl and keyval in (Gdk.KEY_z, Gdk.KEY_Z):
            self.undo_stroke()
            return True

        if ctrl and keyval in (Gdk.KEY_s, Gdk.KEY_S):
            self.save_image()
            return True

        if ctrl and keyval in (Gdk.KEY_c, Gdk.KEY_C):
            self.copy_image()
            return True

        if ctrl and keyval == Gdk.KEY_0:
            self._scale = self._base_scale
            self._rerender_display()
            return True

        return False

    def set_drawing_mode(self, enabled: bool) -> None:
        self._drawing_mode = enabled
        self._active_stroke = None
        self._dragging = False
        self._update_border_style()
        self._update_cursor()

    def undo_stroke(self) -> None:
        if self._strokes:
            self._strokes.pop()
            self._rerender_display()

    def clear_strokes(self) -> None:
        if self._strokes:
            self._strokes.clear()
            self._rerender_display()

    def _compose_pil(self) -> Image.Image:
        """Render the full-resolution image with all drawing strokes composited."""
        img = self._orig_img.copy()
        if self._strokes:
            draw = ImageDraw.Draw(img)
            for stroke in self._strokes:
                _draw_stroke(draw, stroke, scale=1.0)
        return img

    def copy_image(self) -> None:
        copy_pil_to_clipboard(self._compose_pil())

    def save_image(self) -> None:
        dialog = Gtk.FileChooserDialog(
            title="保存截图",
            parent=self,
            action=Gtk.FileChooserAction.SAVE,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL,
            Gtk.ResponseType.CANCEL,
            Gtk.STOCK_SAVE,
            Gtk.ResponseType.OK,
        )
        dialog.set_do_overwrite_confirmation(True)
        dialog.set_current_folder(_default_pictures_dir())
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dialog.set_current_name(f"snip_{timestamp}.png")

        png_filter = Gtk.FileFilter()
        png_filter.set_name("PNG 图片 (*.png)")
        png_filter.add_pattern("*.png")
        dialog.add_filter(png_filter)

        jpg_filter = Gtk.FileFilter()
        jpg_filter.set_name("JPEG 图片 (*.jpg, *.jpeg)")
        jpg_filter.add_pattern("*.jpg")
        jpg_filter.add_pattern("*.jpeg")
        dialog.add_filter(jpg_filter)

        dialog.set_keep_above(True)
        response = dialog.run()
        filename = dialog.get_filename()
        dialog.destroy()

        if response == Gtk.ResponseType.OK and filename:
            img = self._compose_pil()
            lower = filename.lower()
            if lower.endswith((".jpg", ".jpeg")):
                img.convert("RGB").save(filename, format="JPEG", quality=95)
            else:
                if not lower.endswith(".png"):
                    filename += ".png"
                img.save(filename, format="PNG")

    def _build_context_menu(self) -> Gtk.Menu:
        menu = Gtk.Menu()
        menu.attach_to_widget(self, None)

        draw_item = Gtk.CheckMenuItem(label="涂写模式 (在图片上画画)")
        draw_item.set_active(self._drawing_mode)
        draw_item.connect("toggled", lambda item: self.set_drawing_mode(item.get_active()))
        menu.append(draw_item)

        color_item = Gtk.MenuItem(label="画笔颜色")
        color_menu = Gtk.Menu()
        for name, rgba in BRUSH_COLORS:
            ci = Gtk.CheckMenuItem(label=name)
            ci.set_draw_as_radio(True)
            ci.set_active(rgba == self._brush_color)
            ci.connect("activate", self._make_color_cb(rgba))
            color_menu.append(ci)
        color_item.set_submenu(color_menu)
        menu.append(color_item)

        width_item = Gtk.MenuItem(label="画笔粗细")
        width_menu = Gtk.Menu()
        for name, width in BRUSH_WIDTHS:
            wi = Gtk.CheckMenuItem(label=name)
            wi.set_draw_as_radio(True)
            wi.set_active(width == self._brush_width_logical)
            wi.connect("activate", self._make_width_cb(width))
            width_menu.append(wi)
        width_item.set_submenu(width_menu)
        menu.append(width_item)

        undo_item = Gtk.MenuItem(label="撤销上一笔 (Ctrl+Z)")
        undo_item.set_sensitive(bool(self._strokes))
        undo_item.connect("activate", lambda _i: self.undo_stroke())
        menu.append(undo_item)

        clear_item = Gtk.MenuItem(label="清空涂写")
        clear_item.set_sensitive(bool(self._strokes))
        clear_item.connect("activate", lambda _i: self.clear_strokes())
        menu.append(clear_item)

        menu.append(Gtk.SeparatorMenuItem())

        copy_item = Gtk.MenuItem(label="复制图片 (Ctrl+C)")
        copy_item.connect("activate", lambda _i: self.copy_image())
        menu.append(copy_item)

        save_item = Gtk.MenuItem(label="保存图片... (Ctrl+S)")
        save_item.connect("activate", lambda _i: self.save_image())
        menu.append(save_item)

        menu.append(Gtk.SeparatorMenuItem())

        destroy_item = Gtk.MenuItem(label="销毁贴图 (Esc)")
        destroy_item.connect("activate", lambda _i: self.destroy())
        menu.append(destroy_item)

        menu.show_all()
        return menu

    def _show_context_menu(self, event: Gdk.EventButton) -> None:
        self._context_menu = self._build_context_menu()
        self._context_menu.popup_at_pointer(event)

    def _make_color_cb(self, rgba: tuple[int, int, int, int]):
        def _cb(item: Gtk.CheckMenuItem) -> None:
            if item.get_active():
                self._brush_color = rgba
                if not self._drawing_mode:
                    self.set_drawing_mode(True)
        return _cb

    def _make_width_cb(self, width: float):
        def _cb(item: Gtk.CheckMenuItem) -> None:
            if item.get_active():
                self._brush_width_logical = width
                if not self._drawing_mode:
                    self.set_drawing_mode(True)
        return _cb

    def _on_window_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True
        self._context_menu = None
        if self._on_destroy_cb is not None:
            self._on_destroy_cb(self)
