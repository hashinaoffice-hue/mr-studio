"""Draws the app icon and writes icon.png / icon.ico / icon.icns (run once; outputs are committed)."""
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
grad = Image.new("RGBA", (S, S))
px = grad.load()
a, b = (124, 92, 255), (226, 85, 180)
for y in range(S):
    for x in range(S):
        t = (x + y) / (2 * S)
        px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([64, 64, S - 64, S - 64], radius=200, fill=255)
img.paste(grad, (0, 0), mask)
d = ImageDraw.Draw(img)
bars = [0.30, 0.62, 0.42, 0.80, 0.30]
w = 92
gap = (S - 2 * 200 - len(bars) * w) / (len(bars) - 1)
for i, h in enumerate(bars):
    x = 200 + i * (w + gap)
    hh = h * (S - 400)
    d.rounded_rectangle([x, S / 2 - hh / 2, x + w, S / 2 + hh / 2], radius=w / 2, fill=(255, 255, 255, 255))
img.save(os.path.join(HERE, "icon.png"))
img.save(os.path.join(HERE, "icon.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
img.save(os.path.join(HERE, "icon.icns"))
print("icons written")
