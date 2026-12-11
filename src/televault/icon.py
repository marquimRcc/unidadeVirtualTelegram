from __future__ import annotations

from PIL import Image, ImageDraw


BACKGROUND = "#675de0"
FOREGROUND = "#ffffff"


def create_app_icon(size: int = 64) -> Image.Image:
    scale = 4
    dimension = max(16, size) * scale
    factor = dimension / 64
    image = Image.new("RGBA", (dimension, dimension), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def point(x: float, y: float) -> tuple[int, int]:
        return round(x * factor), round(y * factor)

    draw.rounded_rectangle(
        (point(2, 2), point(62, 62)),
        radius=point(15, 15)[0],
        fill=BACKGROUND,
    )
    draw.polygon(
        [
            point(32, 12),
            point(19, 26),
            point(26, 26),
            point(26, 43),
            point(38, 43),
            point(38, 26),
            point(45, 26),
        ],
        fill=FOREGROUND,
    )
    draw.line(
        [point(17, 45), point(17, 52), point(47, 52), point(47, 45)],
        fill=FOREGROUND,
        width=max(2, round(5 * factor)),
        joint="curve",
    )

    resampling = getattr(Image, "Resampling", Image)
    return image.resize((max(16, size), max(16, size)), resampling.LANCZOS)
