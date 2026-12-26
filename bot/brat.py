"""Album covers in the manner of "brat": a flat color and slightly blurred narrow type."""

import io
import random
import re

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont

STYLES = {
    # background, text
    "green": ("#8ace00", "#000000"),
    "white": ("#ffffff", "#000000"),
    "remix": ("#8ace00", "#000000"),      # mirrored
    "scribble": ("#ffffff", "#000000"),   # crossed out by hand
    "banner": ("#8ace00", "#000000"),     # wide
}
FONT = "/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Regular.ttf"
MAX_CHARS = 200
COLOR = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")


def parse(words):
    """'[style] [#background] [#text] some text' to its parts."""
    style, colors = "green", []
    parts = words.split()
    if parts and parts[0].lower() in STYLES and len(parts) > 1:
        style = parts.pop(0).lower()
    while parts and COLOR.fullmatch(parts[0]) and len(colors) < 2:
        colors.append(parts.pop(0))
    return style, colors, " ".join(parts)


def _wrap(draw, text, font, width):
    lines, line = [], ""
    for word in text.split():
        longer = f"{line} {word}".strip()
        if line and draw.textlength(longer, font=font) > width:
            lines.append(line)
            line = word
        else:
            line = longer
    return [*lines, line]


def render(text, style="green", background=None, color=None, font_path=FONT, blur=1.6, softness=0.45):
    """The cover as PNG bytes."""
    style = style if style in STYLES else "green"
    background = ImageColor.getrgb(background or STYLES[style][0])
    color = ImageColor.getrgb(color or STYLES[style][1])
    width, height = (1500, 500) if style == "banner" else (1000, 1000)
    text = text.strip()[:MAX_CHARS] or "brat"

    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    room_w, room_h = width * 0.86, height * 0.86
    for size in range(260, 23, -6):   # the largest type that fits
        font = ImageFont.truetype(font_path, size)
        lines = _wrap(draw, text, font, room_w)
        step = size * 1.02
        if step * len(lines) <= room_h and max(draw.textlength(l, font=font) for l in lines) <= room_w:
            break
    y = (height - step * len(lines)) / 2 + step / 2
    for line in lines:
        draw.text((width / 2, y), line, font=font, fill=255, anchor="mm")
        y += step
    if style == "scribble":
        rng = random.Random(text)
        left, top, right, bottom = mask.getbbox()
        points, x, up = [], left - 20, True
        while x < right + 20:
            points.append((x, (top if up else bottom) + rng.randint(-25, 25)))
            x, up = x + rng.randint(12, 34), not up
        draw.line(points, fill=255, width=7, joint="curve")
    if style == "remix":
        mask = mask.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    # The original looks like a small picture enlarged: shrink, blur, enlarge.
    small = mask.resize((int(width * softness), int(height * softness)), Image.Resampling.BILINEAR)
    mask = small.filter(ImageFilter.GaussianBlur(blur)).resize((width, height), Image.Resampling.BICUBIC)
    cover = Image.new("RGB", (width, height), background)
    cover.paste(Image.new("RGB", (width, height), color), mask=mask)
    out = io.BytesIO()
    cover.save(out, "PNG")
    return out.getvalue()
