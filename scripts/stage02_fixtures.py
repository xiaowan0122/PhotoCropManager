"""Synthetic photos with deterministic asymmetry; no user image inputs."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def chart(width, height):
    image = Image.new("RGB", (width, height), (219, 229, 239))
    draw = ImageDraw.Draw(image)
    unit = min(width, height)
    edge = max(1, unit // 30)
    corner = max(1, unit // 8)
    step = max(1, unit // 10)
    for x in range(step, width, step):
        draw.line((x, 0, x, height), fill="#BFCFE0", width=max(1, unit // 500))
    for y in range(step, height, step):
        draw.line((0, y, width, y), fill="#BFCFE0", width=max(1, unit // 500))
    for rect, color in (
        ((0, 0, width - 1, edge - 1), "#E5A24D"),
        ((0, height - edge, width - 1, height - 1), "#527DA7"),
        ((0, 0, edge - 1, height - 1), "#5B9483"),
        ((width - edge, 0, width - 1, height - 1), "#976AA8"),
        ((0, 0, corner, corner), "#DE5351"),
        ((width - corner - 1, 0, width - 1, corner), "#F4C34D"),
        ((0, height - corner - 1, corner, height - 1), "#3FA18B"),
        ((width - corner - 1, height - corner - 1, width - 1, height - 1), "#6555B0"),
    ):
        draw.rectangle(rect, fill=color)
    cx, cy = width // 2, height // 2
    line = max(1, unit // 180)
    draw.line((cx - corner, cy, cx + corner, cy), fill="#263547", width=line)
    draw.line((cx, cy - corner, cx, cy + corner), fill="#263547", width=line)
    r = max(1, unit // 9)
    x, y = width * 2 // 7, height * 2 // 3
    draw.polygon([(x, y - r), (x - r, y + r), (x + r, y + r)], fill="#D96684", outline="#62334D", width=line)
    r = unit // 14
    x, y = width * 3 // 4, height * 3 // 8
    draw.ellipse((x - r, y - r, x + r, y + r), fill="#6998CB", outline="#365581", width=line)
    if unit >= 80:
        font = ImageFont.load_default(size=max(10, unit // 30))
        for xy, text in (((cx, edge + unit // 22), "TOP  ^"), ((edge + unit // 14, cy), "LEFT"),
                         ((width - edge - unit // 14, cy), "RIGHT")):
            draw.text(xy, text, fill="#21354B", font=font, anchor="mm")
    return image


def generate(path, size, **save_options):
    with chart(*size) as image:
        image.save(path, **save_options)
    return path


if __name__ == "__main__":
    from argparse import ArgumentParser
    from photocropmanager.imaging.safety_manager import validate_filename

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--name", default="synthetic.png", help="PNG leaf filename under tests/generated/")
    args = parser.parse_args()
    name = validate_filename(args.name)
    if (not name.lower().endswith(".png") or min(args.width, args.height) < 1
            or max(args.width, args.height) > 16384 or args.width * args.height > 48_000_000):
        parser.error("需要 PNG 文件名和正尺寸，最多 4800 万像素。")
    directory = Path(__file__).resolve().parents[1] / "tests" / "generated"
    directory.mkdir(exist_ok=True)
    with (directory / name).open("xb") as stream:
        generate(stream, (args.width, args.height), format="PNG")
