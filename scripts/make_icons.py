"""Generate the app icons: eight count dots in a ring, the phrase start in red.

Writes app/icons/icon.svg, icon-192.png and icon-512.png. Pure numpy + zlib, no image library.
Run: uv run python scripts/make_icons.py
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np

ICONS = Path(__file__).resolve().parents[1] / "app" / "icons"
BG = (0, 0, 0)
DOT = (255, 176, 0)
PHRASE = (255, 77, 46)
RING = 0.30  # ring radius, fraction of the size (inside the maskable safe zone)
DOT_R = 0.075


def dots(size: int) -> list[tuple[float, float, tuple[int, int, int]]]:
    c = size / 2
    out = []
    for i in range(8):
        a = -np.pi / 2 + i * np.pi / 4
        out.append(
            (c + RING * size * np.cos(a), c + RING * size * np.sin(a), PHRASE if i == 0 else DOT)
        )
    return out


def png(size: int) -> bytes:
    ss = 4  # supersampling for anti-aliasing
    n = size * ss
    y, x = np.mgrid[0:n, 0:n] + 0.5
    img = np.zeros((n, n, 3), np.float64)
    img[:] = BG
    for cx, cy, colour in dots(n):
        inside = (x - cx) ** 2 + (y - cy) ** 2 <= (DOT_R * n) ** 2
        img[inside] = colour
    img = img.reshape(size, ss, size, ss, 3).mean(axis=(1, 3)).round().astype(np.uint8)
    raw = b"".join(b"\x00" + img[r].tobytes() for r in range(size))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def svg() -> str:
    circles = "".join(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{DOT_R * 100:.1f}" '
        f'fill="#{c[0]:02x}{c[1]:02x}{c[2]:02x}"/>'
        for cx, cy, c in dots(100)
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        f'<rect width="100" height="100" fill="#000"/>{circles}</svg>\n'
    )


def main() -> None:
    ICONS.mkdir(parents=True, exist_ok=True)
    (ICONS / "icon.svg").write_text(svg(), encoding="utf-8", newline="\n")
    for size in (192, 512):
        (ICONS / f"icon-{size}.png").write_bytes(png(size))
    print(f"wrote icons to {ICONS.name}/")


if __name__ == "__main__":
    main()
