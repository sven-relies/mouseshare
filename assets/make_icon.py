"""Draws the app icon. Run on a Mac: writes icon.png, icon.ico and icon.icns."""
import os
import subprocess
import tempfile

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
S = 1024


def draw():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # background: rounded square with a vertical blue gradient
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / S
        gd.line([(0, y), (S, y)], fill=(int(40 + 20 * t), int(110 - 40 * t), int(235 - 60 * t), 255))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([80, 80, S - 80, S - 80], radius=190, fill=255)
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)

    # two screens
    for x0 in (170, 540):
        d.rounded_rectangle([x0, 300, x0 + 314, 520], radius=28, fill=(255, 255, 255, 255))
        d.rounded_rectangle([x0 + 22, 322, x0 + 292, 498], radius=12, fill=(30, 70, 160, 255))
        d.rectangle([x0 + 137, 520, x0 + 177, 590], fill=(255, 255, 255, 255))
        d.rounded_rectangle([x0 + 87, 585, x0 + 227, 615], radius=12, fill=(255, 255, 255, 255))

    # arrow from left to right screen
    d.line([(330, 740), (680, 740)], fill=(255, 255, 255, 255), width=46)
    d.polygon([(660, 670), (780, 740), (660, 810)], fill=(255, 255, 255, 255))

    # mouse cursor on the right screen
    cx, cy = 690, 350
    cur = [(0, 0), (0, 130), (32, 100), (55, 150), (78, 140), (56, 92), (98, 92)]
    d.polygon([(cx + x, cy + y) for x, y in cur], fill=(255, 255, 255, 255), outline=(20, 40, 90, 255))
    return img


def draw_menubar(size=44):
    """Black-on-transparent "template" icon for the Mac menu bar (macOS tints it)."""
    k = size / 44.0
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    black = (0, 0, 0, 255)

    def r(*v):
        return [int(round(x * k)) for x in v]
    for x0 in (2, 24):
        d.rounded_rectangle(r(x0, 8, x0 + 18, 22), radius=int(3 * k), outline=black, width=max(2, int(3 * k)))
        d.rectangle(r(x0 + 7, 22, x0 + 11, 27), fill=black)
        d.rectangle(r(x0 + 3, 27, x0 + 15, 30), fill=black)
    d.rectangle(r(9, 35, 30, 38), fill=black)
    d.polygon([tuple(r(29, 31)), tuple(r(37, 36.5)), tuple(r(29, 42))], fill=black)
    return img


def main():
    draw_menubar().save(os.path.join(HERE, "menubar.png"))
    img = draw()
    img.save(os.path.join(HERE, "icon.png"))
    img.save(os.path.join(HERE, "icon.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    with tempfile.TemporaryDirectory() as tmp:
        iconset = os.path.join(tmp, "icon.iconset")
        os.mkdir(iconset)
        for size in (16, 32, 128, 256, 512):
            img.resize((size, size), Image.LANCZOS).save(os.path.join(iconset, "icon_%dx%d.png" % (size, size)))
            img.resize((size * 2, size * 2), Image.LANCZOS).save(os.path.join(iconset, "icon_%dx%d@2x.png" % (size, size)))
        subprocess.run(["iconutil", "-c", "icns", iconset, "-o", os.path.join(HERE, "icon.icns")], check=True)


if __name__ == "__main__":
    main()
