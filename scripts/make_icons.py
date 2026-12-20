"""Regenerate packaging/icons from the favicon design. Needs Pillow; the results are committed."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "packaging/icons"
# x, y, width, height on the 32x32 grid of voxbridge/ui/favicon.svg
BARS = ((6, 12, 3, 8), (11.5, 8, 3, 16), (17, 5, 3, 22), (22.5, 10, 3, 12))


def render(size=1024):
    scale = size / 32
    image = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=8 * scale, fill="#4778ff")
    for x, y, width, height in BARS:
        draw.rounded_rectangle((x * scale, y * scale, (x + width) * scale, (y + height) * scale),
                               radius=1.5 * scale, fill="white")
    return image


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    icon = render()
    icon.save(OUT / "voxbridge.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    icon.save(OUT / "voxbridge.icns")
