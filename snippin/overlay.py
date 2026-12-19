"""Snipaste-style fullscreen freeze-frame selection overlay (HiDPI native)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, GLib, Gtk
from PIL import Image, ImageDraw, ImageFont

from .capture import set_gtk_image_hidpi


def _default_pictures_dir() -> str:
    home = Path.home()
    for name in ("图片", "Pictures"):
        candidate = home / name
        if candidate.is_dir():
            return str(candidate)
    return str(home)


def _load_badge_font(size_px: int):
    for font_path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if Path(font_path).is_file():
            try:
                return ImageFont.truetype(font_path, size_px)
            except Exception:
                pass
    return ImageFont.load_default()


class OverlayWindow(Gtk.Window):
    """Fullscreen overlay letting the user drag-select a screen region at native resolution."""

    HANDLE_RADIUS = 8

    def __init__(
        self,
        full_img: Image.Image,
        on_copy: Callable[[Image.Image, float, tuple[int, int] | None], None],
        on_pin: Callable[[Image.Image, float, tuple[int, int] | None], None],
        on_cancel: Callable[[], None],
    ) -> None:
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self._full_img = full_img.convert("RGBA")
        self._on_copy = on_copy
        self._on_pin = on_pin
        self._on_cancel = on_cancel
        self._closed = False
        self._render_pending = False

        mon_x, mon_y, disp_w, disp_h, scale_factor = self._detect_monitor_geometry()
        self._mon_x = mon_x
        self._mon_y = mon_y
        self._disp_w = disp_w
        self._disp_h = disp_h
        self._scale_factor = max(1, int(scale_factor))
        self._phys_w = disp_w * self._scale_factor
        self._phys_h = disp_h * self._scale_factor

        self._scale_x = self._full_img.width / float(disp_w)
        self._scale_y = self._full_img.height / float(disp_h)
        self._logical_scale = 1.0 / max(1.0, (self._scale_x + self._scale_y) / 2.0)

        # Keep full physical resolution for crystal-clear HiDPI rendering
        if self._full_img.size == (self._phys_w, self._phys_h):
            self._bright = self._full_img.copy()
        else:
            self._bright = self._full_img.resize(
                (self._phys_w, self._phys_h),
                Image.Resampling.LANCZOS,
            )
        black = Image.new("RGBA", (self._phys_w, self._phys_h), (0, 0, 0, 255))
        self._dimmed = Image.blend(self._bright, black, 0.45)
        self._badge_font = _load_badge_font(12 * self._scale_factor)

        # Selection state in logical display coordinates: (x1, y1, x2, y2)
        self._sel: tuple[int, int, int, int] | None = None
        self._mode: str | None = None
        self._drag_start = (0, 0)
        self._orig_sel: tuple[int, int, int, int] | None = None

        self._setup_window()
        self._setup_ui()
        self._render()

        self.connect("key-press-event", self._on_key_press)
        self.connect("destroy", self._on_destroy)

        self.show_all()
        self._toolbar.hide()
        self.move(self._mon_x, self._mon_y)
        self.fullscreen()
        self.set_keep_above(True)
        self._set_cursor("crosshair")
        self.present()

    def _detect_monitor_geometry(self) -> tuple[int, int, int, int, int]:
        display = Gdk.Display.get_default()
        if display is None:
            return (0, 0, self._full_img.width, self._full_img.height, 1)

        n = display.get_n_monitors()
        if n <= 0:
            return (0, 0, self._full_img.width, self._full_img.height, 1)

        # Find pointer monitor as tie-breaker when multiple monitors share the same size
        pointer_mon = None
        seat = display.get_default_seat()
        if seat is not None:
            pointer = seat.get_pointer()
            if pointer is not None:
                _scr, px, py = pointer.get_position()
                pointer_mon = display.get_monitor_at_point(px, py)

        iw, ih = self._full_img.size
        exact_matches: list[Gdk.Monitor] = []
        ratio_matches: list[Gdk.Monitor] = []
        for i in range(n):
            m = display.get_monitor(i)
            if m is None:
                continue
            geo = m.get_geometry()
            sf = max(1, int(m.get_scale_factor()))
            if (geo.width * sf == iw and geo.height * sf == ih) or (
                geo.width == iw and geo.height == ih
            ):
                exact_matches.append(m)
            elif geo.height > 0 and ih > 0 and abs((geo.width / geo.height) - (iw / ih)) < 0.03:
                ratio_matches.append(m)

        chosen = None
        for pool in (exact_matches, ratio_matches):
            if pool:
                chosen = pointer_mon if pointer_mon in pool else pool[0]
                break
        if chosen is None:
            chosen = pointer_mon or display.get_primary_monitor() or display.get_monitor(0)

        geo = chosen.get_geometry()
        return (geo.x, geo.y, geo.width, geo.height, max(1, int(chosen.get_scale_factor())))

    def _setup_window(self) -> None:
        self.set_title("Snippin Capture")
        self.set_decorated(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_accept_focus(True)
        self.set_default_size(self._disp_w, self._disp_h)

    def _setup_ui(self) -> None:
        css = Gtk.CssProvider()
        css.load_from_data(
            b"""
            #snippin-toolbar {
                background-color: rgba(30, 32, 38, 0.94);
                border: 1px solid rgba(255, 255, 255, 0.18);
                border-radius: 6px;
                padding: 4px 6px;
            }
            #snippin-toolbar button {
                background: transparent;
                color: #f2f4f8;
                border: none;
                border-radius: 4px;
                padding: 5px 10px;
                font-size: 13px;
                min-height: 0;
                min-width: 0;
            }
            #snippin-toolbar button:hover {
                background-color: rgba(71, 133, 217, 0.85);
                color: #ffffff;
            }
            #snippin-toolbar button.cancel-btn:hover {
                background-color: rgba(220, 68, 55, 0.85);
            }
            """
        )
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(),
            css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        self._fixed = Gtk.Fixed()

        self._event_box = Gtk.EventBox()
        self._event_box.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        self._event_box.connect("button-press-event", self._on_button_press)
        self._event_box.connect("button-release-event", self._on_button_release)
        self._event_box.connect("motion-notify-event", self._on_motion)

        self._image = Gtk.Image()
        self._event_box.add(self._image)
        self._fixed.put(self._event_box, 0, 0)

        self._toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._toolbar.set_name("snippin-toolbar")

        btn_pin = Gtk.Button(label="📌 悬停 (F3)")
        btn_pin.connect("clicked", lambda _b: self.confirm_pin())
        self._toolbar.pack_start(btn_pin, False, False, 0)

        btn_save = Gtk.Button(label="💾 保存")
        btn_save.connect("clicked", lambda _b: self._save_selection())
        self._toolbar.pack_start(btn_save, False, False, 0)

        btn_ok = Gtk.Button(label="✓ 复制 (Enter)")
        btn_ok.connect("clicked", lambda _b: self.confirm_copy())
        self._toolbar.pack_start(btn_ok, False, False, 0)

        btn_cancel = Gtk.Button(label="✕ 取消")
        btn_cancel.get_style_context().add_class("cancel-btn")
        btn_cancel.connect("clicked", lambda _b: self.cancel())
        self._toolbar.pack_start(btn_cancel, False, False, 0)

        self._fixed.put(self._toolbar, 0, 0)
        self.add(self._fixed)

    def _set_cursor(self, name: str) -> None:
        gdk_win = self._event_box.get_window()
        if gdk_win is None:
            return
        cursor = Gdk.Cursor.new_from_name(gdk_win.get_display(), name)
        gdk_win.set_cursor(cursor)

    def _normalized_sel(self) -> tuple[int, int, int, int] | None:
        if self._sel is None:
            return None
        x1, y1, x2, y2 = self._sel
        lx1, lx2 = sorted((max(0, min(self._disp_w, x1)), max(0, min(self._disp_w, x2))))
        ly1, ly2 = sorted((max(0, min(self._disp_h, y1)), max(0, min(self._disp_h, y2))))
        if lx2 - lx1 < 4 or ly2 - ly1 < 4:
            return None
        return (lx1, ly1, lx2, ly2)

    def _crop_selection(self) -> tuple[Image.Image, tuple[int, int]] | None:
        sel = self._normalized_sel()
        if sel is None:
            return None
        x1, y1, x2, y2 = sel
        px1 = max(0, min(self._full_img.width, int(round(x1 * self._scale_x))))
        py1 = max(0, min(self._full_img.height, int(round(y1 * self._scale_y))))
        px2 = max(px1 + 1, min(self._full_img.width, int(round(x2 * self._scale_x))))
        py2 = max(py1 + 1, min(self._full_img.height, int(round(y2 * self._scale_y))))
        cropped = self._full_img.crop((px1, py1, px2, py2))
        return cropped, (self._mon_x + x1, self._mon_y + y1)

    def _schedule_render(self) -> None:
        if self._render_pending:
            return
        self._render_pending = True

        def _do() -> bool:
            self._render_pending = False
            if not self._closed:
                self._render()
            return False

        GLib.idle_add(_do)

    def _render(self) -> None:
        sf = self._scale_factor
        frame = self._dimmed.copy()
        sel = self._normalized_sel()
        if sel is not None:
            x1, y1, x2, y2 = sel
            px1, py1, px2, py2 = x1 * sf, y1 * sf, x2 * sf, y2 * sf
            region = self._bright.crop((px1, py1, px2, py2))
            frame.paste(region, (px1, py1))

            draw = ImageDraw.Draw(frame)
            draw.rectangle(
                [px1, py1, px2 - 1, py2 - 1],
                outline=(56, 152, 255, 255),
                width=2 * sf,
            )

            # Resize handles
            mx = (px1 + px2) // 2
            my = (py1 + py2) // 2
            hr = 3 * sf
            for hx, hy in (
                (px1, py1),
                (mx, py1),
                (px2, py1),
                (px1, my),
                (px2, my),
                (px1, py2),
                (mx, py2),
                (px2, py2),
            ):
                draw.rectangle(
                    [hx - hr, hy - hr, hx + hr, hy + hr],
                    fill=(255, 255, 255, 255),
                    outline=(56, 152, 255, 255),
                    width=sf,
                )

            # Crisp HiDPI size badge
            pw = int(round((x2 - x1) * self._scale_x))
            ph = int(round((y2 - y1) * self._scale_y))
            label = f"{pw} × {ph}"
            bbox = draw.textbbox((0, 0), label, font=self._badge_font)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            pad_x = 8 * sf
            pad_y = 4 * sf
            badge_w = tw + pad_x * 2
            badge_h = th + pad_y * 2
            bx = max(0, min(self._phys_w - badge_w, px1))
            by = py1 - badge_h - 6 * sf if py1 >= badge_h + 8 * sf else py1 + 6 * sf
            draw.rectangle([bx, by, bx + badge_w, by + badge_h], fill=(24, 26, 32, 230))
            draw.text(
                (bx + pad_x - bbox[0], by + pad_y - bbox[1]),
                label,
                font=self._badge_font,
                fill=(242, 246, 252, 255),
            )

        set_gtk_image_hidpi(self._image, frame, self._scale_factor)

    def _position_toolbar(self) -> None:
        sel = self._normalized_sel()
        if sel is None or self._mode is not None:
            self._toolbar.hide()
            return

        x1, y1, x2, y2 = sel
        self._toolbar.show_all()
        alloc = self._toolbar.get_preferred_size()[1]
        tb_w = max(alloc.width, 280)
        tb_h = max(alloc.height, 36)

        tx = max(8, min(self._disp_w - tb_w - 8, x2 - tb_w))
        if y2 + 8 + tb_h <= self._disp_h:
            ty = y2 + 8
        elif y1 - 8 - tb_h >= 0:
            ty = y1 - 8 - tb_h
        else:
            ty = max(8, y2 - tb_h - 8)

        self._fixed.move(self._toolbar, tx, ty)

    def _hit_test(self, x: int, y: int) -> str | None:
        sel = self._normalized_sel()
        if sel is None:
            return None
        x1, y1, x2, y2 = sel
        r = self.HANDLE_RADIUS

        near_l = abs(x - x1) <= r
        near_r = abs(x - x2) <= r
        near_t = abs(y - y1) <= r
        near_b = abs(y - y2) <= r
        in_x = x1 - r <= x <= x2 + r
        in_y = y1 - r <= y <= y2 + r

        if near_t and near_l:
            return "nw"
        if near_t and near_r:
            return "ne"
        if near_b and near_l:
            return "sw"
        if near_b and near_r:
            return "se"
        if near_t and in_x:
            return "n"
        if near_b and in_x:
            return "s"
        if near_l and in_y:
            return "w"
        if near_r and in_y:
            return "e"
        if x1 <= x <= x2 and y1 <= y <= y2:
            return "move"
        return None

    def _cursor_for_hit(self, hit: str | None) -> str:
        mapping = {
            "nw": "nw-resize",
            "ne": "ne-resize",
            "sw": "sw-resize",
            "se": "se-resize",
            "n": "n-resize",
            "s": "s-resize",
            "w": "w-resize",
            "e": "e-resize",
            "move": "move",
        }
        return mapping.get(hit or "", "crosshair")

    def _on_button_press(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        x, y = int(event.x), int(event.y)

        if event.button == 3:
            if self._normalized_sel() is not None:
                self._sel = None
                self._mode = None
                self._toolbar.hide()
                self._render()
                self._set_cursor("crosshair")
            else:
                self.cancel()
            return True

        if event.button == 1:
            if event.type == Gdk.EventType._2BUTTON_PRESS:
                if self._hit_test(x, y) == "move":
                    self.confirm_copy()
                    return True

            hit = self._hit_test(x, y)
            self._drag_start = (x, y)
            if hit is not None:
                self._mode = hit
                self._orig_sel = self._normalized_sel()
            else:
                self._mode = "new"
                self._sel = (x, y, x, y)
                self._orig_sel = None
            self._toolbar.hide()
            return True

        return False

    def _on_motion(self, _widget: Gtk.Widget, event: Gdk.EventMotion) -> bool:
        x = max(0, min(self._disp_w, int(event.x)))
        y = max(0, min(self._disp_h, int(event.y)))

        if self._mode is None:
            self._set_cursor(self._cursor_for_hit(self._hit_test(x, y)))
            return False

        if self._mode == "new":
            sx, sy = self._drag_start
            self._sel = (sx, sy, x, y)
        elif self._mode == "move" and self._orig_sel is not None:
            ox1, oy1, ox2, oy2 = self._orig_sel
            dx = x - self._drag_start[0]
            dy = y - self._drag_start[1]
            w = ox2 - ox1
            h = oy2 - oy1
            nx1 = max(0, min(self._disp_w - w, ox1 + dx))
            ny1 = max(0, min(self._disp_h - h, oy1 + dy))
            self._sel = (nx1, ny1, nx1 + w, ny1 + h)
        elif self._orig_sel is not None:
            x1, y1, x2, y2 = self._orig_sel
            if "w" in self._mode:
                x1 = x
            if "e" in self._mode:
                x2 = x
            if "n" in self._mode:
                y1 = y
            if "s" in self._mode:
                y2 = y
            self._sel = (x1, y1, x2, y2)

        self._schedule_render()
        return True

    def _on_button_release(self, _widget: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.button == 1 and self._mode is not None:
            self._mode = None
            self._sel = self._normalized_sel()
            self._render()
            self._position_toolbar()
            return True
        return False

    def _on_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        kv = event.keyval
        if kv == Gdk.KEY_Escape:
            self.cancel()
            return True
        if kv in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            self.confirm_copy()
            return True
        if kv == Gdk.KEY_F3:
            self.confirm_pin()
            return True
        return False

    def confirm_copy(self) -> bool:
        cropped = self._crop_selection()
        if cropped is None:
            return False
        img, pos = cropped
        self._closed = True
        self.destroy()
        self._on_copy(img, self._logical_scale, pos)
        return True

    def confirm_pin(self) -> bool:
        cropped = self._crop_selection()
        if cropped is None:
            return False
        img, pos = cropped
        self._closed = True
        self.destroy()
        self._on_pin(img, self._logical_scale, pos)
        return True

    def _save_selection(self) -> None:
        cropped = self._crop_selection()
        if cropped is None:
            return
        img, _pos = cropped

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
        dialog.set_keep_above(True)

        response = dialog.run()
        filename = dialog.get_filename()
        dialog.destroy()

        if response == Gtk.ResponseType.OK and filename:
            lower = filename.lower()
            if lower.endswith((".jpg", ".jpeg")):
                img.convert("RGB").save(filename, format="JPEG", quality=95)
            else:
                if not lower.endswith(".png"):
                    filename += ".png"
                img.save(filename, format="PNG")
            self._closed = True
            self.destroy()
            self._on_cancel()

    def cancel(self) -> None:
        if not self._closed:
            self._closed = True
            self.destroy()
            self._on_cancel()

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        if not self._closed:
            self._closed = True
            self._on_cancel()
