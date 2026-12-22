"""Shared vector annotation model and Pillow rendering for overlay and pin windows."""

from __future__ import annotations

from dataclasses import dataclass, field

from PIL import ImageDraw

TOOL_NONE = "none"
TOOL_FREEHAND = "freehand"
TOOL_RECT = "rect"
TOOL_ELLIPSE = "ellipse"

BRUSH_COLORS: list[tuple[str, tuple[int, int, int, int], str]] = [
    ("红色", (242, 51, 51, 255), "#f23333"),
    ("黄色", (250, 204, 25, 255), "#facc19"),
    ("绿色", (46, 199, 89, 255), "#2ec759"),
    ("蓝色", (46, 133, 245, 255), "#2e85f5"),
    ("黑色", (25, 25, 25, 255), "#191919"),
    ("白色", (250, 250, 250, 255), "#fafafa"),
]

BRUSH_WIDTHS: list[tuple[str, float]] = [
    ("细", 2.5),
    ("中", 4.5),
    ("粗", 8.5),
]


@dataclass
class Annotation:
    """Vector annotation stored in source-image pixel coordinates."""

    kind: str  # TOOL_FREEHAND, TOOL_RECT, TOOL_ELLIPSE
    color: tuple[int, int, int, int]
    width: float
    points: list[tuple[float, float]] = field(default_factory=list)


def constrain_square(
    start: tuple[float, float],
    end: tuple[float, float],
) -> tuple[float, float]:
    """Constrain (start -> end) bounding box to a 1:1 square (for Shift-drag)."""
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    side = max(abs(dx), abs(dy))
    nx = start[0] + (side if dx >= 0 else -side)
    ny = start[1] + (side if dy >= 0 else -side)
    return (nx, ny)


def draw_segment(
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


def draw_annotation(
    draw: ImageDraw.ImageDraw,
    ann: Annotation,
    scale: float = 1.0,
    offset: tuple[float, float] = (0.0, 0.0),
) -> None:
    """Render a single annotation onto a Pillow ImageDraw surface."""
    if not ann.points:
        return

    ox, oy = offset
    width = max(1.0, ann.width * scale)
    pts = [((x - ox) * scale, (y - oy) * scale) for x, y in ann.points]

    if ann.kind == TOOL_FREEHAND:
        if len(pts) == 1:
            r = max(1.0, width / 2.0)
            x, y = pts[0]
            draw.ellipse((x - r, y - r, x + r, y + r), fill=ann.color)
            return
        for i in range(len(pts) - 1):
            draw_segment(draw, pts[i], pts[i + 1], ann.color, width)
        return

    if len(pts) < 2:
        return

    x1, y1 = pts[0]
    x2, y2 = pts[-1]
    left, right = sorted((x1, x2))
    top, bottom = sorted((y1, y2))
    if right - left < 1.0 and bottom - top < 1.0:
        return

    w_int = max(1, int(round(width)))
    if ann.kind == TOOL_RECT:
        draw.rectangle([left, top, right, bottom], outline=ann.color, width=w_int)
    elif ann.kind == TOOL_ELLIPSE:
        draw.ellipse([left, top, right, bottom], outline=ann.color, width=w_int)


def translate_annotations(
    annotations: list[Annotation],
    dx: float,
    dy: float,
) -> list[Annotation]:
    """Return a copy of annotations shifted by (-dx, -dy) for cropped sub-images."""
    result: list[Annotation] = []
    for ann in annotations:
        result.append(
            Annotation(
                kind=ann.kind,
                color=ann.color,
                width=ann.width,
                points=[(x - dx, y - dy) for x, y in ann.points],
            )
        )
    return result
