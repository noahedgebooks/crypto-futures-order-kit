"""Generate the original SVG design as a PNG-backed ICO; standard library only."""
import math
import struct
import zlib
from pathlib import Path

SIZES = (16, 32, 48, 256)
POINTS = ((56, 172), (104, 124), (140, 144), (200, 72))


def pixel(x, y):
    dx, dy = max(abs(x - 128) - 72, 0), max(abs(y - 128) - 72, 0)
    if math.hypot(dx, dy) > 48:
        return (0, 0, 0, 0)
    for (ax, ay), (bx, by) in zip(POINTS, POINTS[1:]):
        t = max(0, min(1, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) /
                       ((bx - ax) ** 2 + (by - ay) ** 2)))
        if math.hypot(x - ax - t * (bx - ax), y - ay - t * (by - ay)) <= 9:
            return (255, 255, 255, 255)
    return (15, 118, 110, 255)


def png(size):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    raw = bytearray()
    for y in range(size):
        raw.append(0)  # PNG filter: none.
        for x in range(size):
            samples = [pixel((x + (sx + .5) / 4) * 256 / size,
                             (y + (sy + .5) / 4) * 256 / size)
                       for sy in range(4) for sx in range(4)]
            alpha = sum(p[3] for p in samples)
            raw.extend(round(sum(p[c] * p[3] for p in samples) / alpha) if alpha else 0 for c in range(3))
            raw.append(round(alpha / 16))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", size, size, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def build():
    images = [png(size) for size in SIZES]
    offset, entries = 6 + 16 * len(images), []
    for size, image in zip(SIZES, images):
        entries.append(struct.pack("<4B2H2I", size % 256, size % 256, 0, 0, 1, 32, len(image), offset))
        offset += len(image)
    result = struct.pack("<3H", 0, 1, len(images)) + b"".join(entries + images)
    assert len(result) == offset and pixel(128, 200) == (15, 118, 110, 255)
    assert pixel(56, 172) == (255, 255, 255, 255) and pixel(0, 0)[3] == 0
    return result


if __name__ == "__main__":
    Path(__file__).with_name("NoahEdgeKit.ico").write_bytes(build())
