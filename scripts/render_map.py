#!/usr/bin/env python3
"""Pure-stdlib e-ink mini-map GIF89a generator for Greek mythology geographic places.

Renders crisp lossless 8-color grayscale GIF89a locator maps (default 720x480,
3:2 landscape) directly from simplified Public Domain Natural Earth 1:10m
coastline polygons (data/map_coastlines.json), with zero third-party Python
dependencies.

GIF89a (rather than PNG) is emitted because legacy Amazon Kindle Mobi 7 (KF7)
dictionary engines natively decode GIF/JPEG in both lookup popups and full
dictionary views, whereas raw PNG records are silently skipped on Kindle hardware.
"""

from __future__ import annotations

from functools import lru_cache
import json
import math
from pathlib import Path
import struct
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_COASTLINES_PATH = REPO_ROOT / "data" / "map_coastlines.json"

# Hardware-calibrated on Kindle Voyage (300 PPI): fills 100% width in book view
# and automatically hits the maximum inline image cap in the lookup popup.
MAP_WIDTH = 720
MAP_HEIGHT = 480

# Exact 8-color grayscale palette tuned for 16-level Kindle e-ink displays (3-bit GIF GCT).
COLOR_PIN = 0
COLOR_REF_TEXT = 40
COLOR_REF_MARK = 52
COLOR_COAST = 56
COLOR_FRAME = 110
COLOR_COMPASS_BORDER = 165
COLOR_LAND = 218
COLOR_SEA = 255
COLOR_HALO = COLOR_SEA

GIF_PALETTE_GRAY: tuple[int, ...] = (
    COLOR_PIN,
    COLOR_REF_TEXT,
    COLOR_REF_MARK,
    COLOR_COAST,
    COLOR_FRAME,
    COLOR_COMPASS_BORDER,
    COLOR_LAND,
    COLOR_SEA,
)
_GRAY_TO_PALETTE_IDX: dict[int, int] = {v: i for i, v in enumerate(GIF_PALETTE_GRAY)}

# Trigger box deciding between zoomed Aegean view and wider Eastern Mediterranean view.
AEGEAN_TRIGGER = (19.2, 34.9, 30.4, 41.7)  # (min_lon, min_lat, max_lon, max_lat)

# Clipping boundary of data/map_coastlines.json so synthetic clip edges aren't stroked.
COAST_CLIP_EPS = 0.05

# Minimal 5x7 crisp bitmap font (rows as 5-bit masks) for subtle map orientation labels.
_FONT_5X7: dict[str, tuple[int, ...]] = {
    "A": (0b01110, 0b10001, 0b10001, 0b11111, 0b10001, 0b10001, 0b10001),
    "C": (0b01110, 0b10001, 0b10000, 0b10000, 0b10000, 0b10001, 0b01110),
    "E": (0b11111, 0b10000, 0b10000, 0b11110, 0b10000, 0b10000, 0b11111),
    "È": (0b01000, 0b00100, 0b11111, 0b10000, 0b11110, 0b10000, 0b11111),
    "É": (0b00010, 0b00100, 0b11111, 0b10000, 0b11110, 0b10000, 0b11111),
    "G": (0b01110, 0b10001, 0b10000, 0b10111, 0b10001, 0b10001, 0b01110),
    "H": (0b10001, 0b10001, 0b10001, 0b11111, 0b10001, 0b10001, 0b10001),
    "N": (0b10001, 0b11001, 0b10101, 0b10011, 0b10001, 0b10001, 0b10001),
    "R": (0b11110, 0b10001, 0b10001, 0b11110, 0b10100, 0b10010, 0b10001),
    "T": (0b11111, 0b00100, 0b00100, 0b00100, 0b00100, 0b00100, 0b00100),
    " ": (0b00000, 0b00000, 0b00000, 0b00000, 0b00000, 0b00000, 0b00000),
}


@lru_cache(maxsize=4)
def _load_coastlines_cached(resolved_path: Path) -> dict[str, Any]:
    with resolved_path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_coastlines(path: Path = DEFAULT_COASTLINES_PATH) -> dict[str, Any]:
    """Load and cache simplified WGS-84 coastline polygons using a resolved canonical path."""
    return _load_coastlines_cached(Path(path).resolve())


def _compute_aspect_frame(
    frame_name: str,
    width: int = MAP_WIDTH,
    height: int = MAP_HEIGHT,
) -> tuple[float, float, float, float]:
    """Compute a cosine-corrected geographic bounding box covering required bounds without clipping."""
    aspect = width / float(height)
    if frame_name == "aegean":
        req_min_lo, req_max_lo = 18.4, 31.2
        req_min_la, req_max_la = 34.4, 42.2
        center_lon = 24.85
        center_lat = (req_min_la + req_max_la) * 0.5
        cos_lat = math.cos(math.radians(center_lat))
        d_lat = req_max_la - req_min_la
        d_lon = d_lat * aspect / cos_lat
        if d_lon < (req_max_lo - req_min_lo):
            d_lon = req_max_lo - req_min_lo
            d_lat = d_lon * cos_lat / aspect
        min_lo = center_lon - d_lon * 0.5
        max_lo = center_lon + d_lon * 0.5
        min_la = center_lat - d_lat * 0.5
        max_la = center_lat + d_lat * 0.5
        return (round(min_lo, 4), round(min_la, 4), round(max_lo, 4), round(max_la, 4))

    req_min_lo, req_max_lo = 9.8, 46.8
    req_min_la, req_max_la = 27.5, 47.0
    center_lon = (req_min_lo + req_max_lo) * 0.5
    center_lat = (req_min_la + req_max_la) * 0.5
    cos_lat = math.cos(math.radians(center_lat))
    d_lon = req_max_lo - req_min_lo
    d_lat = d_lon * cos_lat / aspect
    if d_lat < (req_max_la - req_min_la):
        d_lat = req_max_la - req_min_la
        d_lon = d_lat * aspect / cos_lat
    min_lo = center_lon - d_lon * 0.5
    max_lo = center_lon + d_lon * 0.5
    min_la = center_lat - d_lat * 0.5
    max_la = center_lat + d_lat * 0.5
    return (round(min_lo, 4), round(min_la, 4), round(max_lo, 4), round(max_la, 4))


def choose_map_frame(
    lat: float,
    lon: float,
    *,
    width: int = MAP_WIDTH,
    height: int = MAP_HEIGHT,
) -> tuple[str, tuple[float, float, float, float]]:
    """Select zoomed Aegean frame when inside trigger bounds, else Eastern Mediterranean."""
    min_lo, min_la, max_lo, max_la = AEGEAN_TRIGGER
    frame_name = "aegean" if (min_la <= lat <= max_la and min_lo <= lon <= max_lo) else "mediterranean"
    return frame_name, _compute_aspect_frame(frame_name, width, height)


def project_point(
    lat: float,
    lon: float,
    frame: tuple[float, float, float, float],
    width: int = MAP_WIDTH,
    height: int = MAP_HEIGHT,
) -> tuple[float, float]:
    """Project (lat, lon) onto pixel coordinates (x, y) within frame."""
    min_lon, min_lat, max_lon, max_lat = frame
    x = (lon - min_lon) / (max_lon - min_lon) * (width - 1)
    y = (max_lat - lat) / (max_lat - min_lat) * (height - 1)
    return x, y


def _set_px(buf: bytearray, width: int, height: int, x: int, y: int, val: int) -> None:
    if 0 <= x < width and 0 <= y < height:
        buf[y * width + x] = val


def _draw_line(
    buf: bytearray,
    width: int,
    height: int,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    val: int,
) -> None:
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    while True:
        _set_px(buf, width, height, x0, y0, val)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def _draw_thick_line(
    buf: bytearray,
    width: int,
    height: int,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    val: int,
    thickness: int = 1,
) -> None:
    _draw_line(buf, width, height, x0, y0, x1, y1, val)
    if thickness >= 2:
        _draw_line(buf, width, height, x0 + 1, y0, x1 + 1, y1, val)
        _draw_line(buf, width, height, x0, y0 + 1, x1, y1 + 1, val)


def _draw_filled_disk(
    buf: bytearray,
    width: int,
    height: int,
    cx: float,
    cy: float,
    radius: float,
    val: int,
) -> None:
    r2 = radius * radius
    x_min = max(0, int(math.floor(cx - radius)))
    x_max = min(width - 1, int(math.ceil(cx + radius)))
    y_min = max(0, int(math.floor(cy - radius)))
    y_max = min(height - 1, int(math.ceil(cy + radius)))
    for y in range(y_min, y_max + 1):
        dy = y - cy
        dy2 = dy * dy
        row_off = y * width
        for x in range(x_min, x_max + 1):
            dx = x - cx
            if dx * dx + dy2 <= r2:
                buf[row_off + x] = val


def _draw_text(
    buf: bytearray,
    width: int,
    height: int,
    x0: int,
    y0: int,
    text: str,
    *,
    pixel_scale: int = 1,
    val: int = COLOR_REF_TEXT,
    halo: int | None = COLOR_HALO,
) -> None:
    """Draw compact 5x7 uppercase bitmap text scaled cleanly by integer pixel_scale."""
    ps = max(1, pixel_scale)
    glyphs = [_FONT_5X7.get(ch, _FONT_5X7[" "]) for ch in text.upper()]
    step = 6 * ps
    if halo is not None:
        pad = ps
        for gi, rows in enumerate(glyphs):
            gx = x0 + gi * step
            for ry, mask in enumerate(rows):
                for rx in range(5):
                    if mask & (1 << (4 - rx)):
                        px0, py0 = gx + rx * ps, y0 + ry * ps
                        for py in range(py0 - pad, py0 + ps + pad):
                            for px in range(px0 - pad, px0 + ps + pad):
                                _set_px(buf, width, height, px, py, halo)
    for gi, rows in enumerate(glyphs):
        gx = x0 + gi * step
        for ry, mask in enumerate(rows):
            for rx in range(5):
                if mask & (1 << (4 - rx)):
                    px0, py0 = gx + rx * ps, y0 + ry * ps
                    for py in range(py0, py0 + ps):
                        for px in range(px0, px0 + ps):
                            _set_px(buf, width, height, px, py, val)


def _draw_compass_badge(
    buf: bytearray,
    width: int,
    height: int,
    *,
    scale: float,
    pixel_scale: int,
) -> None:
    """Draw a proportionally scaled white-backed north compass indicator (N + arrow)."""
    ps = max(1, pixel_scale)
    pad = max(6, int(round(6.0 * scale)))
    bw = 11 * ps + 8
    bh = 15 * ps + 10
    x1, y1 = pad, pad
    x2, y2 = pad + bw, pad + bh
    for y in range(y1, y2 + 1):
        for x in range(x1, x2 + 1):
            if x in (x1, x2) or y in (y1, y2):
                _set_px(buf, width, height, x, y, COLOR_COMPASS_BORDER)
            else:
                _set_px(buf, width, height, x, y, COLOR_HALO)
    mid_x = (x1 + x2) // 2
    ay_top = y1 + 3 * ps
    ay_bot = y1 + 8 * ps
    arr = 2 * ps + 1
    _draw_thick_line(buf, width, height, mid_x, ay_top, mid_x, ay_bot, COLOR_REF_MARK, ps)
    _draw_thick_line(
        buf, width, height, mid_x, ay_top, mid_x - arr, ay_top + arr, COLOR_REF_MARK, ps
    )
    _draw_thick_line(
        buf, width, height, mid_x, ay_top, mid_x + arr, ay_top + arr, COLOR_REF_MARK, ps
    )
    _draw_text(
        buf,
        width,
        height,
        mid_x - (5 * ps) // 2,
        ay_bot + 2 * ps,
        "N",
        pixel_scale=ps,
        val=COLOR_REF_MARK,
        halo=None,
    )


def _is_on_clip_edge(
    a: list[float], b: list[float], clip_bbox: list[float]
) -> bool:
    min_lo, min_la, max_lo, max_la = clip_bbox
    if abs(a[0] - min_lo) < COAST_CLIP_EPS and abs(b[0] - min_lo) < COAST_CLIP_EPS:
        return True
    if abs(a[0] - max_lo) < COAST_CLIP_EPS and abs(b[0] - max_lo) < COAST_CLIP_EPS:
        return True
    if abs(a[1] - min_la) < COAST_CLIP_EPS and abs(b[1] - min_la) < COAST_CLIP_EPS:
        return True
    if abs(a[1] - max_la) < COAST_CLIP_EPS and abs(b[1] - max_la) < COAST_CLIP_EPS:
        return True
    return False


def _rasterize_land_and_coasts(
    buf: bytearray,
    width: int,
    height: int,
    coast_data: dict[str, Any],
    frame: tuple[float, float, float, float],
) -> None:
    """Fill land polygons via scanline even-odd rasterization and stroke coastline borders."""
    polygons: list[list[list[float]]] = coast_data["polygons"]
    clip_bbox: list[float] = coast_data["bbox"]
    min_lon, min_lat, max_lon, max_lat = frame

    projected_rings: list[tuple[list[tuple[float, float]], list[list[float]]]] = []
    all_edges: list[tuple[float, float, float, float]] = []

    for ring in polygons:
        lons = [p[0] for p in ring]
        lats = [p[1] for p in ring]
        if max(lons) < min_lon or min(lons) > max_lon or max(lats) < min_lat or min(lats) > max_lat:
            continue
        proj = [project_point(p[1], p[0], frame, width, height) for p in ring]
        projected_rings.append((proj, ring))
        n = len(proj)
        for i in range(n):
            x1, y1 = proj[i]
            x2, y2 = proj[(i + 1) % n]
            if y1 == y2:
                continue
            if y1 < y2:
                all_edges.append((y1, y2, x1, (x2 - x1) / (y2 - y1)))
            else:
                all_edges.append((y2, y1, x2, (x1 - x2) / (y1 - y2)))

    # Scanline even-odd fill across all rings simultaneously (handles holes cleanly).
    for y in range(height):
        sy = y + 0.5
        xs: list[float] = []
        for y_min, y_max, x_at_min, inv_slope in all_edges:
            if y_min <= sy < y_max:
                xs.append(x_at_min + (sy - y_min) * inv_slope)
        if len(xs) < 2:
            continue
        xs.sort()
        row_off = y * width
        for i in range(0, len(xs) - 1, 2):
            x_start = max(0, int(math.ceil(xs[i])))
            x_end = min(width - 1, int(math.floor(xs[i + 1])))
            for x in range(x_start, x_end + 1):
                buf[row_off + x] = COLOR_LAND

    # Stroke true coastlines (skipping artificial bbox clip edges).
    for proj, raw_ring in projected_rings:
        n = len(proj)
        for i in range(n):
            j = (i + 1) % n
            if _is_on_clip_edge(raw_ring[i], raw_ring[j], clip_bbox):
                continue
            x0, y0 = proj[i]
            x1, y1 = proj[j]
            if max(x0, x1) < -1 or min(x0, x1) > width or max(y0, y1) < -1 or min(y0, y1) > height:
                continue
            _draw_line(
                buf,
                width,
                height,
                int(round(x0)),
                int(round(y0)),
                int(round(x1)),
                int(round(y1)),
                COLOR_COAST,
            )


@lru_cache(maxsize=8)
def _render_base_map_bytes(
    frame_name: str,
    width: int,
    height: int,
    coastlines_path: Path,
) -> bytes:
    """Rasterize and cache the static land + coastline base layer per frame & resolution."""
    coast_data = load_coastlines(coastlines_path)
    frame = _compute_aspect_frame(frame_name, width, height)
    buf = bytearray([COLOR_SEA]) * (width * height)
    _rasterize_land_and_coasts(buf, width, height, coast_data, frame)
    return bytes(buf)


def _draw_reference_annotations(
    buf: bytearray,
    width: int,
    height: int,
    frame_name: str,
    frame: tuple[float, float, float, float],
    pin_x: float,
    pin_y: float,
    lang: str,
    *,
    scale: float,
    pixel_scale: int,
) -> None:
    """Draw unobtrusive geographic orientation cues (Athens/Crete or Greece) avoiding the pin."""
    is_fr = lang.lower().startswith("fr")
    ps = max(1, pixel_scale)

    if frame_name == "aegean":
        ax, ay = project_point(37.97, 23.72, frame, width, height)
        if math.hypot(pin_x - ax, pin_y - ay) > 16.0 * scale:
            axi, ayi = int(round(ax)), int(round(ay))
            h_r = max(2, int(round(2.0 * scale)))
            m_r = max(1, int(round(1.2 * scale)))
            for oy in range(-h_r, h_r + 1):
                for ox in range(-h_r, h_r + 1):
                    _set_px(buf, width, height, axi + ox, ayi + oy, COLOR_HALO)
            for oy in range(-m_r, m_r + 1):
                for ox in range(-m_r, m_r + 1):
                    _set_px(buf, width, height, axi + ox, ayi + oy, COLOR_REF_MARK)
            lbl_w = 3 * 6 * ps
            lbl_x = axi + h_r + 2 * ps
            lbl_y = ayi - (7 * ps) // 2
            if pin_x > ax and math.hypot(pin_x - (lbl_x + lbl_w * 0.5), pin_y - ay) < 20.0 * scale:
                lbl_x = axi - h_r - 2 * ps - lbl_w
            if math.hypot(pin_x - (lbl_x + lbl_w * 0.5), pin_y - ay) > 18.0 * scale:
                _draw_text(buf, width, height, lbl_x, lbl_y, "ATH", pixel_scale=ps)

        crete_lbl = "CRÈTE" if is_fr else "CRETE"
        cx, cy = project_point(34.72, 24.85, frame, width, height)
        lx = int(round(cx)) - (len(crete_lbl) * 6 * ps) // 2
        ly = int(round(cy)) - (7 * ps) // 2
        if math.hypot(pin_x - cx, pin_y - cy) > 22.0 * scale:
            _draw_text(buf, width, height, lx, ly, crete_lbl, pixel_scale=ps)
    else:
        gr_lbl = "GRÈCE" if is_fr else "GREECE"
        gx, gy = project_point(34.2, 23.0, frame, width, height)
        lx = int(round(gx)) - (len(gr_lbl) * 6 * ps) // 2
        ly = int(round(gy)) - (7 * ps) // 2
        if math.hypot(pin_x - gx, pin_y - gy) > 24.0 * scale:
            _draw_text(buf, width, height, lx, ly, gr_lbl, pixel_scale=ps)


def _draw_target_pin(
    buf: bytearray,
    width: int,
    height: int,
    px: float,
    py: float,
    *,
    scale: float,
) -> None:
    """Draw a high-contrast e-ink target bullseye (white halo -> black ring -> white -> black dot)."""
    _draw_filled_disk(buf, width, height, px, py, 8.2 * scale, COLOR_HALO)
    _draw_filled_disk(buf, width, height, px, py, 6.2 * scale, COLOR_PIN)
    _draw_filled_disk(buf, width, height, px, py, 3.8 * scale, COLOR_HALO)
    _draw_filled_disk(buf, width, height, px, py, 2.1 * scale, COLOR_PIN)


def _draw_border(buf: bytearray, width: int, height: int) -> None:
    thickness = 2 if width >= 400 else 1
    for t in range(thickness):
        for x in range(width):
            buf[t * width + x] = COLOR_FRAME
            buf[(height - 1 - t) * width + x] = COLOR_FRAME
        for y in range(height):
            buf[y * width + t] = COLOR_FRAME
            buf[y * width + (width - 1 - t)] = COLOR_FRAME


def encode_grayscale_gif(buf: bytearray, width: int, height: int) -> bytes:
    """Encode an 8-color grayscale pixel buffer into a deterministic lossless GIF89a image."""
    if not (0 < width <= 65535 and 0 < height <= 65535):
        raise ValueError(f"GIF dimensions must be within 1..65535, got {width}x{height}")
    if len(buf) != width * height:
        raise ValueError(f"Buffer size {len(buf)} != {width * height}")

    indices = [
        _GRAY_TO_PALETTE_IDX[px]
        if px in _GRAY_TO_PALETTE_IDX
        else min(range(len(GIF_PALETTE_GRAY)), key=lambda i: abs(GIF_PALETTE_GRAY[i] - px))
        for px in buf
    ]

    # 8 palette entries -> 3-bit LZW minimum code size (clear=8, EOI=9).
    min_code_size = 3
    clear_code = 1 << min_code_size
    eoi_code = clear_code + 1

    out_bytes = bytearray()
    bit_buf = 0
    bit_count = 0

    def emit(code: int, size: int) -> None:
        nonlocal bit_buf, bit_count
        bit_buf |= code << bit_count
        bit_count += size
        while bit_count >= 8:
            out_bytes.append(bit_buf & 0xFF)
            bit_buf >>= 8
            bit_count -= 8

    code_size = min_code_size + 1
    next_code = eoi_code + 1
    table: dict[tuple[int, int], int] = {}
    emit(clear_code, code_size)

    prefix = indices[0]
    for k in indices[1:]:
        pair = (prefix, k)
        found = table.get(pair)
        if found is not None:
            prefix = found
        else:
            emit(prefix, code_size)
            if next_code < 4096:
                table[pair] = next_code
                next_code += 1
                if next_code - 1 == (1 << code_size) and code_size < 12:
                    code_size += 1
            else:
                emit(clear_code, code_size)
                table.clear()
                code_size = min_code_size + 1
                next_code = eoi_code + 1
            prefix = k

    emit(prefix, code_size)
    emit(eoi_code, code_size)
    if bit_count > 0:
        out_bytes.append(bit_buf & 0xFF)

    # Pack LZW bitstream into <=255-byte GIF data sub-blocks.
    image_data = bytearray([min_code_size])
    for off in range(0, len(out_bytes), 255):
        chunk = out_bytes[off : off + 255]
        image_data.append(len(chunk))
        image_data.extend(chunk)
    image_data.append(0)

    gct = bytearray()
    for gray in GIF_PALETTE_GRAY:
        gct.extend((gray, gray, gray))

    # Logical Screen Descriptor: GCT=1, color_res=7 (8-bit), sort=0, gct_size=2 (2^(2+1)=8 colors).
    lsd = struct.pack("<HHBBB", width, height, 0b11110010, len(GIF_PALETTE_GRAY) - 1, 0)
    img_desc = struct.pack("<BHHHHB", 0x2C, 0, 0, width, height, 0)
    return b"GIF89a" + lsd + bytes(gct) + img_desc + bytes(image_data) + b"\x3B"


def decode_grayscale_gif(data: bytes) -> tuple[int, int, bytearray]:
    """Minimal pure-stdlib GIF89a decoder for unit-test round-trip verification."""
    if len(data) < 13 or data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ValueError("Not a valid GIF header")
    width, height, packed, _, _ = struct.unpack_from("<HHBBB", data, 6)
    pos = 13
    palette: list[int] = []
    if packed & 0x80:
        gct_count = 1 << ((packed & 0x07) + 1)
        for i in range(gct_count):
            palette.append(data[pos + i * 3])
        pos += gct_count * 3
    if data[pos] != 0x2C:
        raise ValueError(f"Expected Image Descriptor 0x2C at {pos}, got 0x{data[pos]:02X}")
    pos += 10
    min_code_size = data[pos]
    pos += 1

    stream = bytearray()
    while pos < len(data):
        sub_len = data[pos]
        pos += 1
        if sub_len == 0:
            break
        stream.extend(data[pos : pos + sub_len])
        pos += sub_len

    clear_code = 1 << min_code_size
    eoi_code = clear_code + 1
    code_size = min_code_size + 1
    bit_pos = 0
    total_bits = len(stream) * 8

    def next_code_val(size: int) -> int:
        nonlocal bit_pos
        if bit_pos + size > total_bits:
            raise ValueError("Unexpected end of LZW bitstream")
        val = 0
        for b in range(size):
            byte_idx = (bit_pos + b) >> 3
            bit_idx = (bit_pos + b) & 7
            if stream[byte_idx] & (1 << bit_idx):
                val |= 1 << b
        bit_pos += size
        return val

    dictionary: list[list[int]] = [[i] for i in range(clear_code)] + [[], []]
    pixels = bytearray()
    prev_seq: list[int] | None = None

    while True:
        code = next_code_val(code_size)
        if code == clear_code:
            dictionary = [[i] for i in range(clear_code)] + [[], []]
            code_size = min_code_size + 1
            prev_seq = None
            continue
        if code == eoi_code:
            break
        if code < len(dictionary):
            seq = dictionary[code]
        elif code == len(dictionary) and prev_seq is not None:
            seq = prev_seq + [prev_seq[0]]
        else:
            raise ValueError(f"Invalid LZW code {code} (dict len {len(dictionary)})")
        for idx in seq:
            pixels.append(palette[idx] if palette else idx)
        if prev_seq is not None and len(dictionary) < 4096:
            dictionary.append(prev_seq + [seq[0]])
            if len(dictionary) == (1 << code_size) and code_size < 12:
                code_size += 1
        prev_seq = seq

    return width, height, pixels


def render_place_map_gif(
    lat: float,
    lon: float,
    *,
    lang: str = "fr",
    coastlines_path: Path = DEFAULT_COASTLINES_PATH,
    width: int = MAP_WIDTH,
    height: int = MAP_HEIGHT,
) -> bytes:
    """Render a complete lossless 8-color grayscale e-ink locator map GIF89a for (lat, lon)."""
    frame_name, frame = choose_map_frame(lat, lon, width=width, height=height)
    scale = min(width / 240.0, height / 180.0)
    pixel_scale = max(1, int(round(scale)))

    resolved_coastlines = Path(coastlines_path).resolve()
    buf = bytearray(_render_base_map_bytes(frame_name, width, height, resolved_coastlines))
    pin_x, pin_y = project_point(lat, lon, frame, width, height)
    _draw_reference_annotations(
        buf,
        width,
        height,
        frame_name,
        frame,
        pin_x,
        pin_y,
        lang,
        scale=scale,
        pixel_scale=pixel_scale,
    )
    _draw_compass_badge(buf, width, height, scale=scale, pixel_scale=pixel_scale)
    _draw_target_pin(buf, width, height, pin_x, pin_y, scale=scale)
    _draw_border(buf, width, height)
    return encode_grayscale_gif(buf, width, height)
