"""Render a small, self-contained SVG from the shapes and text stored on a board."""

import math
import re
from html import escape
from typing import Any

from syna.storage.download import INLINE_TYPES

SVG_TYPE = "image/svg+xml"
IMAGE_TYPES = INLINE_TYPES | {SVG_TYPE}
_HEX_COLOR = re.compile(r"#[\da-fA-F]{3}(?:[\da-fA-F]{3})?", re.ASCII)
_XML_CONTROLS = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _number(value: Any, default: float = 0) -> float:
    # Bounds keep malformed realtime values from breaking the drawing or its view box.
    if type(value) in (int, float) and -1e7 <= value <= 1e7:
        return round(float(value), 2)
    return default


def _color(value: Any, default: str) -> str:
    return value if isinstance(value, str) and _HEX_COLOR.fullmatch(value) else default


def render(
    snapshot: dict[str, Any] | None,
    *,
    outline: bool = False,
    images: dict[str, str] | None = None,
) -> bytes | None:
    elements = (snapshot or {}).get("elements", [])
    shapes: list[str] = []
    bounds: list[tuple[float, float]] = []
    image_defs: dict[str, tuple[str, str]] = {}
    for element in elements:
        if not isinstance(element, dict) or element.get("isDeleted") is True:
            continue
        kind = element.get("type")
        x, y = (_number(element.get(key)) for key in ("x", "y"))
        w, h = (max(_number(element.get(key), 40), 1) for key in ("width", "height"))
        angle = _number(element.get("angle"))
        stroke = "currentColor" if outline else _color(element.get("strokeColor"), "currentColor")
        fill = "none" if outline else _color(element.get("backgroundColor"), "none")
        left, top, right, bottom = 0.0, 0.0, w, h
        shape: str
        if kind == "ellipse":
            shape = f'<ellipse cx="{w / 2}" cy="{h / 2}" rx="{w / 2}" ry="{h / 2}"/>'
        elif kind == "diamond":
            shape = f'<polygon points="{w / 2},0 {w},{h / 2} {w / 2},{h} 0,{h / 2}"/>'
        elif kind in ("line", "arrow", "freedraw"):
            raw = element.get("points")
            points = (
                [
                    (_number(point[0]), _number(point[1]))
                    for point in raw
                    if isinstance(point, list) and len(point) >= 2
                ]
                if isinstance(raw, list)
                else []
            )
            if len(points) < 2:
                points = [(0, 0), (w, h)]
            xs, ys = zip(*points, strict=True)
            left, top, right, bottom = min(xs), min(ys), max(xs), max(ys)
            step = max(1, math.ceil((len(points) - 1) / 48))
            coords = " ".join(f"{px},{py}" for px, py in [*points[:-1:step], points[-1]])
            arrow = ' marker-end="url(#arrow)"' if kind == "arrow" else ""
            shape = f'<polyline points="{coords}" fill="none"{arrow}/>'
        elif kind == "text":
            size = max(1, _number(element.get("fontSize"), 20))
            value = element.get("text")
            lines = value[:300].split("\n", 7)[:7] if isinstance(value, str) else [""]
            if outline:
                shape = "".join(
                    f'<rect y="{i * size * 1.25}" height="{size / 3}" '
                    f'width="{min(w, max(size, len(line) * size / 2))}"/>'
                    for i, line in enumerate(lines)
                )
                shape = f'<g fill="{stroke}" stroke="none">{shape}</g>'
            else:
                label = "".join(
                    f'<tspan x="0" y="{size * (1 + i * 1.25)}">'
                    f"{escape(_XML_CONTROLS.sub('', line))}</tspan>"
                    for i, line in enumerate(lines)
                )
                shape = (
                    f'<text fill="{stroke}" stroke="none" font-family="sans-serif" '
                    f'font-size="{size}" xml:space="preserve">{label}</text>'
                )
            bottom = max(bottom, size * len(lines) * 1.25)
        elif kind == "image" and not outline and images is not None:
            file_id = element.get("fileId")
            if not isinstance(file_id, str) or file_id not in images:
                return None
            image_id = f"image{len(image_defs)}"
            image_id, _ = image_defs.setdefault(file_id, (image_id, images[file_id]))
            scale = element.get("scale")
            sx, sy = (
                (-1 if scale[0] == -1 else 1, -1 if scale[1] == -1 else 1)
                if isinstance(scale, list) and len(scale) == 2
                else (1, 1)
            )
            shape = (
                f'<use href="#{image_id}" transform="translate({w if sx < 0 else 0} '
                f'{h if sy < 0 else 0}) scale({sx * w} {sy * h})"/>'
            )
        else:
            dash = ' stroke-dasharray="4 3"' if kind in ("frame", "magicframe") else ""
            shape = f'<rect width="{w}" height="{h}"{dash}/>'
        cx, cy = (left + right) / 2, (top + bottom) / 2
        cos, sin = math.cos(angle), math.sin(angle)
        for px, py in ((left, top), (left, bottom), (right, top), (right, bottom)):
            dx, dy = px - cx, py - cy
            bounds.append((x + cx + cos * dx - sin * dy, y + cy + sin * dx + cos * dy))
        shapes.append(
            f'<g transform="translate({x} {y}) rotate({math.degrees(angle):.2f} {cx} {cy})" '
            f'stroke="{stroke}" fill="{fill}">{shape}</g>'
        )
        if len(shapes) == 400:
            break
    if not shapes:
        return None
    xs, ys = zip(*bounds, strict=True)
    width, height = max(xs) - min(xs), max(ys) - min(ys)
    pad = max(width, height, 1) * 0.06
    view_box = (
        f"{min(xs) - pad:.4f} {min(ys) - pad:.4f} {width + 2 * pad:.4f} {height + 2 * pad:.4f}"
    )
    stroke_width = max(width, height, 1) / 280
    image_markup = "".join(
        f'<image id="{image_id}" width="1" height="1" preserveAspectRatio="none" href="{url}"/>'
        for image_id, url in image_defs.values()
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view_box}" width="640" height="480" '
        f'stroke-width="{stroke_width:.4f}" stroke-linejoin="round" stroke-linecap="round">'
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" '
        'markerWidth="6" markerHeight="6" orient="auto">'
        '<path d="M 1 1 L 9 5 L 1 9" fill="none" stroke="currentColor"/>'
        f"</marker>{image_markup}</defs>" + "".join(shapes) + "</svg>"
    ).encode()
