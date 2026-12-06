"""纯 Python 生成应用图标（PNG），供 PWA 与 APK 使用。"""

import json
import struct
import zlib
from pathlib import Path

from .config import load_app_meta
from .utils import ensure_dir, hex_to_rgb, is_light_color, parse_hex_color


def _crc32(data):
    return zlib.crc32(data) & 0xFFFFFFFF


def _png_chunk(kind, data):
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", _crc32(kind + data))
    )


def _encode_png(width, height, pixels):
    """pixels: list of (r,g,b,a) rows, length width*height."""
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter None
        start = y * width
        for x in range(width):
            raw.extend(pixels[start + x])
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _png_chunk(b"IEND", b"")
    )


def _point_in_polygon(x, y, points):
    inside = False
    j = len(points) - 1
    for i in range(len(points)):
        xi, yi = points[i]
        xj, yj = points[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def make_icon_png(size, theme_color="#0F766E", supersample=2):
    """生成圆角方形底 + 白色闪电的图标。返回 PNG bytes。"""
    size = int(size)
    if size < 16:
        size = 16
    ss = max(1, int(supersample))
    w = size * ss
    bg = hex_to_rgb(parse_hex_color(theme_color))
    fg = (15, 23, 42) if is_light_color(theme_color) else (255, 255, 255)
    radius = w * 0.22
    margin = max(1.0, w * 0.015)
    # 闪电多边形（归一化坐标）
    bolt = [
        (0.57, 0.10), (0.27, 0.53), (0.46, 0.53),
        (0.39, 0.90), (0.74, 0.43), (0.54, 0.43),
    ]
    bolt_px = [(x * w, y * w) for x, y in bolt]
    pixels = [(0, 0, 0, 0)] * (w * w)
    for y in range(w):
        for x in range(w):
            # 圆角矩形
            dx = max(margin + radius - x, 0, x - (w - margin - radius))
            dy = max(margin + radius - y, 0, y - (w - margin - radius))
            if dx * dx + dy * dy > radius * radius:
                continue
            color = bg
            if _point_in_polygon(x + 0.5, y + 0.5, bolt_px):
                color = fg
            pixels[y * w + x] = (color[0], color[1], color[2], 255)

    if ss > 1:
        out = []
        area = ss * ss
        for y in range(size):
            for x in range(size):
                r = g = b = a = 0
                for yy in range(ss):
                    base = (y * ss + yy) * w + x * ss
                    for xx in range(ss):
                        pr, pg, pb, pa = pixels[base + xx]
                        r += pr * pa
                        g += pg * pa
                        b += pb * pa
                        a += pa
                if a:
                    out.append((r // a, g // a, b // a, a // area))
                else:
                    out.append((0, 0, 0, 0))
        pixels = out
    return _encode_png(size, size, pixels)


def write_icon(path, size, theme_color, supersample=None):
    path = Path(path)
    ensure_dir(path.parent)
    if supersample is None:
        supersample = 1 if int(size) >= 256 else 2
    path.write_bytes(make_icon_png(size, theme_color, supersample=supersample))
    return path


def ensure_pwa_icons(project, meta=None):
    """为 Web 项目补齐 192/512 PNG 图标，并尽量补进 manifest。"""
    project = Path(project)
    meta = meta or load_app_meta(project, create=False)
    theme = meta.get("theme_color", "#0F766E")
    made = []
    for size in (192, 512):
        path = project / ("icon-%d.png" % size)
        if not path.exists() or path.stat().st_size < 200:
            write_icon(path, size, theme)
            made.append(path.name)
    manifest_path = project / "manifest.webmanifest"
    if manifest_path.exists():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                icons = data.get("icons")
                if not isinstance(icons, list):
                    icons = []
                existing = {str(item.get("src")) for item in icons if isinstance(item, dict)}
                changed = False
                for size in (192, 512):
                    src = "icon-%d.png" % size
                    if src not in existing:
                        icons.append(
                            {"src": src, "sizes": "%dx%d" % (size, size), "type": "image/png", "purpose": "any"}
                        )
                        changed = True
                if changed:
                    data["icons"] = icons
                    manifest_path.write_text(
                        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                    )
        except (OSError, ValueError):
            pass
    return made


def write_android_icons(res_dir, theme_color):
    """写入 Android mipmap 图标，返回生成的相对路径列表。"""
    res_dir = Path(res_dir)
    densities = {
        "mdpi": 48,
        "hdpi": 72,
        "xhdpi": 96,
        "xxhdpi": 144,
        "xxxhdpi": 192,
    }
    made = []
    for density, size in densities.items():
        folder = res_dir / ("mipmap-" + density)
        ensure_dir(folder)
        data = make_icon_png(size, theme_color)
        for name in ("ic_launcher.png", "ic_launcher_round.png"):
            path = folder / name
            path.write_bytes(data)
            made.append(str(path.relative_to(res_dir)).replace("\\", "/"))
    return made
