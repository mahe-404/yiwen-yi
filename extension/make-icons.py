"""生成扩展图标：青绿色圆角方块 + 白色文本行（上实下虚，寓意原文/译文）。"""
import struct
import zlib
import os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")
os.makedirs(OUT, exist_ok=True)

TEAL = (13, 148, 136, 255)
WHITE = (255, 255, 255, 255)
MINT = (167, 243, 208, 255)


def rounded_rect(x, y, w, h, r, size):
    """判断像素是否在圆角矩形内"""
    if x < 0 or y < 0 or x >= size or y >= size:
        return False
    cx = min(max(x, r), size - 1 - r)
    cy = min(max(y, r), size - 1 - r)
    if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
        return True
    return False


def make(size):
    px = [[(0, 0, 0, 0)] * size for _ in range(size)]
    r = max(3, int(size * 0.22))

    for y in range(size):
        for x in range(size):
            if rounded_rect(x, y, size, size, r, size):
                px[y][x] = TEAL

    # 三条文本行：前两条实（原文），第三条浅色断行（译文）
    pad = int(size * 0.20)
    line_h = max(2, int(size * 0.085))
    gap = max(2, int(size * 0.10))
    top = int(size * 0.27)

    def bar(x0, x1, y0, color):
        for y in range(y0, min(y0 + line_h, size)):
            for x in range(x0, min(x1, size)):
                px[y][x] = color

    bar(pad, size - pad, top, WHITE)
    bar(pad, size - pad, top + line_h + gap, WHITE)
    short = int(size * 0.30)
    bar(pad, size - pad - short, top + 2 * (line_h + gap), MINT)

    return px


def write_png(path, px):
    size = len(px)
    raw = b""
    for row in px:
        raw += b"\x00" + b"".join(bytes(p) for p in row)
    comp = zlib.compress(raw, 9)

    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", comp)
    png += chunk(b"IEND", b"")
    with open(path, "wb") as fh:
        fh.write(png)
    return len(png)


for s in (16, 48, 128):
    p = os.path.join(OUT, f"icon{s}.png")
    n = write_png(p, make(s))
    print(f"icon{s}.png  {s}x{s}  {n} bytes")
print("done")
