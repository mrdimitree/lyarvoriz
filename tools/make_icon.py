"""Малює іконку Лярворіза: аватарка, розсічена діагональним лезом. Один набір чисел дає і SVG, і ICO.

  python tools/make_icon.py        ->  assets/icon.svg, assets/icon.ico
"""
import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets")

SIZE = 256
TILE = "#181818"          # плитка під іконку
FACE = "#ececec"          # світле коло
PERSON = "#7a7a7a"        # силует
BLADE = "#2563eb"         # той самий акцент, що й головна кнопка
CENTER, RADIUS = 128, 90
HEAD = (128, 108, 26)     # x, y, r
SHOULDERS = [(56, 230), (60, 160), (100, 144), (128, 144), (156, 144), (196, 160), (200, 230)]
SHIFT = 4                 # на скільки половини розходяться вздовж нормалі до розрізу
BLADE_FROM, BLADE_TO, BLADE_WIDTH = (205, 51), (51, 205), 10

SVG = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {SIZE} {SIZE}" width="{SIZE}" height="{SIZE}">
  <title>Лярворіз</title>
  <defs>
    <clipPath id="circle"><circle cx="{CENTER}" cy="{CENTER}" r="{RADIUS}"/></clipPath>
    <clipPath id="upper"><polygon points="-50,-50 306,-50 -50,306"/></clipPath>
    <clipPath id="lower"><polygon points="306,-50 306,306 -50,306"/></clipPath>
    <g id="avatar">
      <circle cx="{CENTER}" cy="{CENTER}" r="{RADIUS}" fill="{FACE}"/>
      <g clip-path="url(#circle)" fill="{PERSON}">
        <circle cx="{HEAD[0]}" cy="{HEAD[1]}" r="{HEAD[2]}"/>
        <path d="M {SHOULDERS[0][0]} {SHOULDERS[0][1]} C {SHOULDERS[1][0]} {SHOULDERS[1][1]} {SHOULDERS[2][0]} {SHOULDERS[2][1]} {SHOULDERS[3][0]} {SHOULDERS[3][1]} C {SHOULDERS[4][0]} {SHOULDERS[4][1]} {SHOULDERS[5][0]} {SHOULDERS[5][1]} {SHOULDERS[6][0]} {SHOULDERS[6][1]} Z"/>
      </g>
    </g>
  </defs>
  <rect width="{SIZE}" height="{SIZE}" rx="56" fill="{TILE}"/>
  <g clip-path="url(#upper)"><use href="#avatar" transform="translate(-{SHIFT} -{SHIFT})"/></g>
  <g clip-path="url(#lower)"><use href="#avatar" transform="translate({SHIFT} {SHIFT})"/></g>
  <line x1="{BLADE_FROM[0]}" y1="{BLADE_FROM[1]}" x2="{BLADE_TO[0]}" y2="{BLADE_TO[1]}" stroke="{BLADE}" stroke-width="{BLADE_WIDTH}" stroke-linecap="round"/>
</svg>
"""


def bezier(p0, p1, p2, p3, steps=40):
    return [tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t ** 2 * c + t ** 3 * d
                  for a, b, c, d in zip(p0, p1, p2, p3)) for t in (i / steps for i in range(steps + 1))]


def render(px=1024):
    """Те саме, що SVG, у растрі: малюємо у великому розмірі й стискаємо."""
    k = px / SIZE

    def s(v):
        return v * k

    tile = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    ImageDraw.Draw(tile).rounded_rectangle([0, 0, px - 1, px - 1], radius=s(56), fill=TILE)

    avatar = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(avatar)
    d.ellipse([s(CENTER - RADIUS), s(CENTER - RADIUS), s(CENTER + RADIUS), s(CENTER + RADIUS)], fill=FACE)
    person = Image.new("L", (px, px), 0)
    pd = ImageDraw.Draw(person)
    pd.ellipse([s(HEAD[0] - HEAD[2]), s(HEAD[1] - HEAD[2]), s(HEAD[0] + HEAD[2]), s(HEAD[1] + HEAD[2])], fill=255)
    curve = bezier(SHOULDERS[0], SHOULDERS[1], SHOULDERS[2], SHOULDERS[3]) + bezier(SHOULDERS[3], SHOULDERS[4], SHOULDERS[5], SHOULDERS[6])
    pd.polygon([(s(x), s(y)) for x, y in curve], fill=255)
    circle = Image.new("L", (px, px), 0)
    ImageDraw.Draw(circle).ellipse([s(CENTER - RADIUS), s(CENTER - RADIUS), s(CENTER + RADIUS), s(CENTER + RADIUS)], fill=255)
    mask = Image.composite(person, Image.new("L", (px, px), 0), circle)
    avatar.paste(Image.new("RGBA", (px, px), PERSON), (0, 0), mask)

    def half(upper):
        side = Image.new("L", (px, px), 0)
        points = [(-50, -50), (306, -50), (-50, 306)] if upper else [(306, -50), (306, 306), (-50, 306)]
        ImageDraw.Draw(side).polygon([(s(x), s(y)) for x, y in points], fill=255)
        piece = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        piece.paste(avatar, (0, 0), side)
        dx = round(s(-SHIFT if upper else SHIFT))
        moved = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        moved.paste(piece, (dx, dx))
        return moved

    out = tile.copy()
    out.alpha_composite(half(True))
    out.alpha_composite(half(False))
    blade = ImageDraw.Draw(out)
    a, b, w = (s(BLADE_FROM[0]), s(BLADE_FROM[1])), (s(BLADE_TO[0]), s(BLADE_TO[1])), s(BLADE_WIDTH)
    blade.line([a, b], fill=BLADE, width=round(w))
    for x, y in (a, b):
        blade.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=BLADE)
    return out


def main():
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "icon.svg"), "w", encoding="utf-8", newline="\n") as f:
        f.write(SVG)
    big = render()
    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = [big.resize((n, n), Image.LANCZOS) for n in sizes]
    frames[-1].save(os.path.join(OUT, "icon.ico"), format="ICO", sizes=[(n, n) for n in sizes], append_images=frames[:-1])
    big.resize((256, 256), Image.LANCZOS).save(os.path.join(OUT, "icon.png"))
    print("assets/icon.svg, icon.ico, icon.png")


if __name__ == "__main__":
    main()
