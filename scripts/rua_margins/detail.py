"""Request a second physical interpretation, with local context for each proposal."""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont
from rua_panel.menu import answer
from rua_surface.menu import packet as original


def packet(rgb, items, words, model):
    body, _ = original(rgb, items, words, model)
    source = Image.fromarray(rgb)
    canvas = Image.new("RGB", (768, 256 * ((len(items) + 2) // 3)), "#eeeeee")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype("DejaVuSans-Bold.ttf", 22)
    for i, (k, p) in enumerate(items.items()):
        x, y, w, h = p.box
        u, v = x + w // 2, y + h // 2
        r = round(max(w, h) * 1.12)
        tile = source.crop((u - r, v - r, u + r, v + r)).resize(
            (246, 246), Image.Resampling.LANCZOS
        )
        left, top = (i % 3) * 256 + 5, (i // 3) * 256 + 5
        canvas.paste(tile, (left, top))
        draw.rectangle((left, top, left + 29, top + 29), fill="black")
        draw.text((left + 15, top + 15), k, font=font, anchor="mm", fill="white")
    out = BytesIO()
    canvas.save(out, format="PNG")
    payload = out.getvalue()
    body["messages"][0]["content"] = (
        "Inspect the central item in each close-up. Every tile is from one tabletop, "
        "and every label is unique. Select only the individual solid stacking blocks "
        "the operator requested, with no specified order. Texture, material or illumination "
        "may differ. Reject any flat pattern, attached part, larger prop or tool. "
        "If all required blocks are available and there is no additional action or constraint, "
        "respond U then their labels. Otherwise respond X."
    )
    body["messages"][1]["content"][0]["image_url"]["url"] = (
        "data:image/png;base64," + b64encode(payload).decode()
    )
    body["messages"][1]["content"][1]["text"] = words
    body["grammar"] = (
        'root ::= "X" | "U" tag tag tag? tag?\ntag ::= '
        + " | ".join('"' + k + '"' for k in items)
        + "\n"
    )
    return body, sha256(payload).hexdigest()


def choose(*args):
    return answer(packet(*args), args[-1])
