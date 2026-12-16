# -*- coding: utf-8 -*-
"""生成 assets/icon.ico（只需在开发期运行一次，依赖 Pillow）"""
import os
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "assets")
os.makedirs(OUT, exist_ok=True)

S = 1024


def gradient(size):
    img = Image.new("RGB", (size, size))
    d = ImageDraw.Draw(img)
    top = (255, 96, 90)
    bottom = (214, 48, 58)
    for y in range(size):
        t = y / (size - 1)
        c = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        d.line([(0, y), (size, y)], fill=c)
    return img


def rounded_mask(size, radius):
    m = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return m


def build():
    base = gradient(S)
    mask = rounded_mask(S, int(S * 0.235))
    icon = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    icon.paste(base, (0, 0), mask)

    d = ImageDraw.Draw(icon)
    # 居中播放三角（白），不再带下载箭头
    cx, cy = S * 0.5, S * 0.5
    r = S * 0.205
    tri = [(cx - r * 0.62, cy - r), (cx - r * 0.62, cy + r), (cx + r * 1.05, cy)]
    d.polygon(tri, fill=(255, 255, 255, 255))

    sizes = [16, 24, 32, 48, 64, 128, 256]
    icon.save(os.path.join(OUT, "icon.ico"), format="ICO",
              sizes=[(s, s) for s in sizes])
    icon.resize((256, 256), Image.LANCZOS).save(os.path.join(OUT, "icon.png"))
    print("written:", os.path.join(OUT, "icon.ico"))


if __name__ == "__main__":
    build()
