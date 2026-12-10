from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


BASE_DIR = Path(__file__).resolve().parent
SIZE = 256


def build_icon() -> Image.Image:
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((10, 10, 246, 246), radius=48, fill="#153d36", outline="#d9f4e9", width=4)

    panel = ((43, 39), (215, 39), (185, 125), (70, 125))
    draw.polygon(panel, fill="#087f75")
    for fraction in (0.25, 0.5, 0.75):
        top = (43 + (215 - 43) * fraction, 39)
        bottom = (70 + (185 - 70) * fraction, 125)
        draw.line((top, bottom), fill="#71dfca", width=4)
    left_mid = (43 + (70 - 43) * 0.5, 39 + (125 - 39) * 0.5)
    right_mid = (215 + (185 - 215) * 0.5, 39 + (125 - 39) * 0.5)
    draw.line((left_mid, right_mid), fill="#71dfca", width=4)
    draw.line((*panel, panel[0]), fill="#e4fff5", width=5, joint="curve")

    draw.ellipse((198, 20, 226, 48), fill="#ffd15c")
    font_path = Path.home().parent / ".." / "Windows" / "Fonts" / "arialbd.ttf"
    if not font_path.exists():
        font_path = Path(r"C:\Windows\Fonts\arialbd.ttf")
    font = ImageFont.truetype(str(font_path), 57)
    text_bounds = draw.textbbox((0, 0), "PV", font=font, stroke_width=0)
    draw.text((25, 138 - text_bounds[1]), "PV", font=font, fill="#ffffff", stroke_width=1, stroke_fill="#153d36")

    wire = "#d9f4e9"
    draw.line((25, 208, 79, 208), fill=wire, width=8)
    draw.polygon(((79, 182), (126, 208), (79, 234)), fill="#ffd15c")
    draw.line((136, 176, 136, 240), fill=wire, width=8)
    draw.line((140, 208, 231, 208), fill=wire, width=8)
    return image


if __name__ == "__main__":
    icon = build_icon()
    icon.save(BASE_DIR / "pv_dashboard.png")
    icon.save(BASE_DIR / "pv_dashboard.ico", format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])