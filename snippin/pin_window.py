"""Always-on-top floating pin window with native HiDPI rendering and vector annotations."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, GLib, Gtk
from PIL import Image, ImageDraw

from .annotations import (
    BRUSH_COLORS,
    BRUSH_WIDTHS,
    TOOL_ELLIPSE,
    TOOL_FREEHAND,
    TOOL_NONE,
    TOOL_RECT,
    Annotation,
    constrain_square,
    draw_annotation,
    draw_segment,
)
from .capture import copy_pil_to_clipboard, set_gtk_image_hidpi


def _default_pictures_dir() -> str:
    home = Path.home()
    for name in ("图片", "Pictures"):
        candidate = home / name
        if candidate.is_dir():
            return str(candidate)
    return str(home)


class PinWindow(Gtk.Window):
    """Floating frameless always-on-top window supporting drag, zoom, and annotations."""

    BORDER_PX = 2

    def __init__(
        self,
        image: Image.Image,
        initial_scale: float | None = None,
        initial_pos: tuple[int, int] | None = None,
        initial_annotations: list[Annotation] | None = None,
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

        self._tool: str = TOOL_NONE
        self._brush_color = BRUSH_COLORS[0][1]
        self._brush_width_logical = BRUSH_WIDTHS[1][1]
        self._annotations: list[Annotation] = list(initial_annotations or [])
        self._active_ann: Annotation | None = None
        self._flush_pending = False
        self._destroyed = False

        self._dragging = False
        self._drag_start_root = (0.0, 0.0)
        self._drag_start_win = (0, 0)
        self._context_menu: Gtk.Menu | None = None

        self._committed_img: Image.Image | None = None
        self._display_img: Image.Image | None = None
        self._display_draw: ImageDraw.ImageDraw | None = None
        self._css_provider = Gtk.CssProvider()

        self._setup_window(initial_pos)
        self._setup_widgets()
        self._update_border_style()
        self._rerender_display()

        self.connect("key-press-event", self._on_key_press)
        self.connect("map-event", self._on_map_event)
        self.connect("destroy", self._on_window_destroy)

        self.show_all()
        if initial_pos is not None:
            self.move(
                max(0, initial_pos[0] - self.BORDER_PX),
                max(0, initial_pos[1] - self.BORDER_PX),
            )
        self.stick()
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
        self.stick()
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_accept_focus(True)
        if initial_pos is None:
            self.set_position(Gtk.WindowPosition.MOUSE)

    def _on_map_event(self, _widget: Gtk.Widget, _event: Gdk.EventAny) -> bool:
        # Re-assert sticky & always-on-top after mapping so Mutter pins across all workspaces
        self.stick()
        self.set_keep_above(True)
        return False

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
        color = "#f25926" if self._tool != TOOL_NONE else "#3898ff"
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
        if self._tool != TOOL_NONE:
            cursor_name = "crosshair"
        elif self._dragging:
            cursor_name = "grabbing"
        else:
            cursor_name = "grab"
        cursor = Gdk.Cursor.new_from_name(display, cursor_name)
        gdk_win.set_cursor(cursor)

    def _rerender_display(self) -> None:
        disp_w = max(40, int(round(self._img_w * self._scale)))
        disp_h = max(40, int(round(self._img_h * self._scale)))
        phys_w = disp_w * self._scale_factor
        phys_h = disp_h * self._scale_factor

        if abs(phys_w - self._img_w) <= 1 and abs(phys_h - self._img_h) <= 1:
            img = self._orig_img.copy()
            ann_scale = 1.0
        else:
            img = self._orig_img.resize((phys_w, phys_h), Image.Resampling.LANCZOS)
            ann_scale = phys_w / float(self._img_w)

        draw = ImageDraw.Draw(img)
        for ann in self._annotations:
            draw_annotation(draw, ann, scale=ann_scale)

        self._committed_img = img.copy()
        self._display_img = img
        self._display_draw = draw
        set_gtk_image_hidpi(self._image_widget, img, self._scale_factor)
        self.resize(disp_w + self.BORDER_PX * 2, disp_h + self.BORDER_PX * 2)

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

    def _widget_to_image(self, x: float, y: float) -> tuple[float, float]:
        ix = (x - self.BORDER_PX) / self._scale
        iy = (y - self.BORDER_PX) / self._scale
        ix = max(0.0, min(float(self._img_w), ix))
        iy = max(0.0, min(float(self._img_h), iy))
        return (ix, iy)

    def _on_button_press(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.button == 3:
            self._dragging = False
            self._active_ann = None
            self._show_context_menu(event)
            return True

        if event.button == 1:
            if self._tool != TOOL_NONE:
                pt = self._widget_to_image(event.x, event.y)
                img_width = self._brush_width_logical / max(0.2, self._scale)
                pts = [pt] if self._tool == TOOL_FREEHAND else [pt, pt]
                ann = Annotation(
                    kind=self._tool,
                    color=self._brush_color,
                    width=img_width,
                    points=pts,
                )
                if self._display_img is not None:
                    self._committed_img = self._display_img.copy()
                self._annotations.append(ann)
                self._active_ann = ann
                if self._tool == TOOL_FREEHAND and self._display_draw is not None and self._display_img is not None:
                    s = self._display_img.width / float(self._img_w)
                    draw_annotation(self._display_draw, ann, scale=s)
                    self._schedule_flush()
                return True
            else:
                self._dragging = True
                self._drag_start_root = (event.x_root, event.y_root)
                self._drag_start_win = self.get_position()
                self._update_cursor()
                return True
        return False

    def _on_motion(self, _widget: Gtk.Widget, event: Gdk.EventMotion) -> bool:
        if self._tool != TOOL_NONE and self._active_ann is not None:
            pt = self._widget_to_image(event.x, event.y)
            if self._active_ann.kind == TOOL_FREEHAND:
                last = self._active_ann.points[-1]
                if (pt[0] - last[0]) ** 2 + (pt[1] - last[1]) ** 2 >= 0.5:
                    self._active_ann.points.append(pt)
                    if self._display_draw is not None and self._display_img is not None:
                        s = self._display_img.width / float(self._img_w)
                        p1 = (last[0] * s, last[1] * s)
                        p2 = (pt[0] * s, pt[1] * s)
                        w = max(1.0, self._active_ann.width * s)
                        draw_segment(self._display_draw, p1, p2, self._active_ann.color, w)
                        self._schedule_flush()
            else:
                shift = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
                start = self._active_ann.points[0]
                end = constrain_square(start, pt) if shift else pt
                end = (max(0.0, min(float(self._img_w), end[0])), max(0.0, min(float(self._img_h), end[1])))
                self._active_ann.points[1] = end
                if self._committed_img is not None:
                    preview = self._committed_img.copy()
                    draw = ImageDraw.Draw(preview)
                    s = preview.width / float(self._img_w)
                    draw_annotation(draw, self._active_ann, scale=s)
                    self._display_img = preview
                    self._display_draw = draw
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
            if self._active_ann is not None:
                if self._active_ann.kind != TOOL_FREEHAND and len(self._active_ann.points) >= 2:
                    p1, p2 = self._active_ann.points[0], self._active_ann.points[1]
                    if abs(p2[0] - p1[0]) < 2.0 and abs(p2[1] - p1[1]) < 2.0:
                        self._annotations.pop()
                        self._rerender_display()
                    elif self._display_img is not None:
                        self._committed_img = self._display_img.copy()
                        set_gtk_image_hidpi(self._image_widget, self._display_img, self._scale_factor)
                elif self._display_img is not None:
                    self._committed_img = self._display_img.copy()
                self._active_ann = None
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
            if self._tool != TOOL_NONE:
                self.set_tool(TOOL_NONE)
            else:
                self.destroy()
            return True

        if ctrl and keyval in (Gdk.KEY_z, Gdk.KEY_Z):
            self.undo_annotation()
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

    def set_tool(self, tool_id: str) -> None:
        self._tool = tool_id
        self._active_ann = None
        self._dragging = False
        self._update_border_style()
        self._update_cursor()

    def set_drawing_mode(self, enabled: bool) -> None:
        self.set_tool(TOOL_FREEHAND if enabled else TOOL_NONE)

    def undo_annotation(self) -> None:
        if self._annotations:
            self._annotations.pop()
            self._rerender_display()

    def clear_annotations(self) -> None:
        if self._annotations:
            self._annotations.clear()
            self._rerender_display()

    def _compose_pil(self) -> Image.Image:
        """Render the full-resolution image with all annotations composited."""
        img = self._orig_img.copy()
        if self._annotations:
            draw = ImageDraw.Draw(img)
            for ann in self._annotations:
                draw_annotation(draw, ann, scale=1.0)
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

        tool_items = [
            (TOOL_NONE, "拖动模式 (自由移动贴图)"),
            (TOOL_FREEHAND, "✎ 画笔涂写"),
            (TOOL_RECT, "□ 矩形 / 正方形框 (Shift画正方形)"),
            (TOOL_ELLIPSE, "○ 圆形 / 椭圆框 (Shift画正圆)"),
        ]
        for tool_id, label in tool_items:
            ti = Gtk.CheckMenuItem(label=label)
            ti.set_draw_as_radio(True)
            ti.set_active(self._tool == tool_id)
            ti.connect("activate", self._make_tool_cb(tool_id))
            menu.append(ti)

        menu.append(Gtk.SeparatorMenuItem())

        color_item = Gtk.MenuItem(label="画笔颜色")
        color_menu = Gtk.Menu()
        for name, rgba, _hex in BRUSH_COLORS:
            ci = Gtk.CheckMenuItem(label=name)
            ci.set_draw_as_radio(True)
            ci.set_active(rgba == self._brush_color)
            ci.connect("activate", self._make_color_cb(rgba))
            color_menu.append(ci)
        color_item.set_submenu(color_menu)
        menu.append(color_item)

        width_item = Gtk.MenuItem(label="线条粗细")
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
        undo_item.set_sensitive(bool(self._annotations))
        undo_item.connect("activate", lambda _i: self.undo_annotation())
        menu.append(undo_item)

        clear_item = Gtk.MenuItem(label="清空标注")
        clear_item.set_sensitive(bool(self._annotations))
        clear_item.connect("activate", lambda _i: self.clear_annotations())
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

    def _make_tool_cb(self, tool_id: str):
        def _cb(item: Gtk.CheckMenuItem) -> None:
            if item.get_active():
                self.set_tool(tool_id)
        return _cb

    def _make_color_cb(self, rgba: tuple[int, int, int, int]):
        def _cb(item: Gtk.CheckMenuItem) -> None:
            if item.get_active():
                self._brush_color = rgba
                if self._tool == TOOL_NONE:
                    self.set_tool(TOOL_FREEHAND)
        return _cb

    def _make_width_cb(self, width: float):
        def _cb(item: Gtk.CheckMenuItem) -> None:
            if item.get_active():
                self._brush_width_logical = width
                if self._tool == TOOL_NONE:
                    self.set_tool(TOOL_FREEHAND)
        return _cb

    def _on_window_destroy(self, _widget: Gtk.Widget) -> None:
        self._destroyed = True
        self._context_menu = None
        if self._on_destroy_cb is not None:
            self._on_destroy_cb(self)
