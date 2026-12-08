"""Whether a logo has a see-through background: a port of api/_lib/imageAlpha.js."""

from __future__ import annotations

import struct
import zlib

SIGNATURE = b"\x89PNG\r\n\x1a\n"
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def _paeth(left: int, up: int, up_left: int) -> int:
    estimate = left + up - up_left
    a, b, c = abs(estimate - left), abs(estimate - up), abs(estimate - up_left)
    return left if a <= b and a <= c else (up if b <= c else up_left)


def _read_png(data: bytes):
    if not isinstance(data, (bytes, bytearray)) or len(data) < 33 or data[:8] != SIGNATURE:
        return None
    header = None
    transparency = None
    chunks = []
    offset = 8
    while offset + 8 <= len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        kind = data[offset + 4 : offset + 8].decode("latin-1")
        chunk = data[offset + 8 : offset + 8 + length]
        if kind == "IHDR":
            width, height = struct.unpack(">II", chunk[:8])
            header = {"width": width, "height": height, "depth": chunk[8], "colour_type": chunk[9], "interlace": chunk[12]}
        elif kind == "tRNS":
            transparency = chunk
        elif kind == "IDAT":
            chunks.append(chunk)
        elif kind == "IEND":
            break
        offset += 12 + length
    if not header:
        return None
    return {**header, "transparency": transparency, "data": b"".join(chunks)}


def _edge_alphas(png) -> list[int]:
    width, height, channels = png["width"], png["height"], CHANNELS[png["colour_type"]]
    stride = width * channels
    raw = zlib.decompress(png["data"])
    rows = []
    previous = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        kind = raw[start]
        line = bytearray(raw[start + 1 : start + 1 + stride])
        line.extend(b"\0" * (stride - len(line)))
        for x in range(stride):
            left = line[x - channels] if x >= channels else 0
            up = previous[x]
            up_left = previous[x - channels] if x >= channels else 0
            add = left if kind == 1 else up if kind == 2 else (left + up) >> 1 if kind == 3 else _paeth(left, up, up_left) if kind == 4 else 0
            line[x] = (line[x] + add) & 255
        rows.append(line)
        previous = line

    def alpha_at(x, y):
        return rows[y][x * channels + channels - 1]

    alphas = []
    for x in range(width):
        alphas += [alpha_at(x, 0), alpha_at(x, height - 1)]
    for y in range(height):
        alphas += [alpha_at(0, y), alpha_at(width - 1, y)]
    return alphas


def has_transparent_background(data: bytes, content_type: str = "image/png") -> bool:
    if content_type != "image/png":
        return False
    try:
        png = _read_png(data)
        if not png or png["interlace"]:
            return bool(png and png["transparency"] is not None)
        if png["colour_type"] in (3, 0, 2):
            return png["transparency"] is not None
        if png["depth"] != 8:
            return False
        alphas = _edge_alphas(png)
        see_through = sum(1 for alpha in alphas if alpha < 250)
        return see_through / len(alphas) > 0.05
    except Exception:  # noqa: BLE001 - unreadable means opaque, as Node
        return False
