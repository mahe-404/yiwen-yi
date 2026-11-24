#!/usr/bin/env python
"""生成 医文译.exe 的图标（青绿圆角方块 + 白色「译」）。

为什么单独一个脚本而不是塞进打包流程：图标是设计资产，改一次就固化；
打包脚本只管拼装。生成的 packaging/icon.ico 由 build.spec 引用。

用法： python make-icon.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
OUT_ICO = HERE / "icon.ico"
OUT_PNG = HERE / "icon-256.png"

# 与 Web 界面同色系：--accent #0d9488，暗部偏深
TOP = (13, 148, 136)
BOTTOM = (12, 106, 98)
SIZE = 1024
FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyhbd.ttc",   # 微软雅黑 Bold
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
]


def rounded_gradient(size: int, radius_ratio: float = 0.22) -> Image.Image:
    grad = Image.new("RGB", (1, size))
    for y in range(size):
        t = y / max(1, size - 1)
        grad.putpixel(
            (0, y),
            tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)),
        )
    grad = grad.resize((size, size), Image.Resampling.BILINEAR)

    mask = Image.new("L", (size, size), 0)
    pad = int(size * 0.02)
    ImageDraw.Draw(mask).rounded_rectangle(
        [pad, pad, size - 1 - pad, size - 1 - pad],
        radius=int(size * radius_ratio),
        fill=255,
    )
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    return img


def pick_font(px: int) -> ImageFont.FreeTypeFont:
    for p in FONT_CANDIDATES:
        if Path(p).exists():
            return ImageFont.truetype(p, px)
    return ImageFont.load_default()


def draw_glyph(img: Image.Image, text: str = "译") -> None:
    """把字画在正中。用 bbox 精确居中，避免字体自带行距导致偏上。"""
    d = ImageDraw.Draw(img)
    size = img.width
    px = int(size * 0.62)
    font = pick_font(px)
    box = d.textbbox((0, 0), text, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    x = (size - w) / 2 - box[0]
    y = (size - h) / 2 - box[1]
    # 描一层极浅的同色投影，让白字在浅色刻度下也不糊
    d.text((x, y + size * 0.004), text, font=font, fill=(0, 0, 0, 40))
    d.text((x, y), text, font=font, fill=(255, 255, 255, 255))


def main() -> int:
    base = rounded_gradient(SIZE)
    draw_glyph(base)

    base.resize((256, 256), Image.Resampling.LANCZOS).save(OUT_PNG)
    print(f"[OK] {OUT_PNG.name}")

    # ICO 里塞多尺寸，Windows 在任务栏/资源管理器/大图标视图各取所需
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    base.resize((256, 256), Image.Resampling.LANCZOS).save(OUT_ICO, sizes=sizes)
    print(f"[OK] {OUT_ICO.name}  {OUT_ICO.stat().st_size} bytes  {len(sizes)} 个尺寸")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
