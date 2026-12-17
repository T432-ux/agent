"""Ask about a proposed moving item using off-centre cues that leave it visible."""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import math

from PIL import Image, ImageDraw

STYLES = ("whole", "detail", "foil")
GUIDE = (
    "Before any action, identify the object the user wants picked up or moved. "
    "The black and yellow corner brackets mark one proposed object at their center. "
    "Check its identity, color, and any specified starting position. "
    "Do not confuse the moving object with its destination or with a nearby alternative. "
    "Y means the marked object is the requested moving item. "
    "N means it is a different item. X means the evidence is inconclusive. "
    "Reply with just one letter."
)
EXTRA = " The right side enlarges the same point at two scales."


def candidate(program):
    parts = [s for s in (program or []) if len(s) == 3 and s[0] in "GILRP"]
    if len(parts) != 1:
        return None
    return parts[0]


def alternate(command, items, options):
    if not command:
        return None
    _, src, ref = command
    old = items[src]
    choices = [k for k in options if k not in (src, ref)]
    if not choices:
        return None
    return min(
        choices,
        key=lambda k: (items[k].form != old.form, math.dist(items[k].xy, old.xy), k),
    )


def bracket(image, x, y, r):
    layer = ImageDraw.Draw(image)
    t = max(6, int(r * 0.60))
    for i in (-1, 1):
        for j in (-1, 1):
            x1, y1 = x + i * r, y + j * r
            shape = [(x1 - i * t, y1), (x1, y1), (x1, y1 - j * t)]
            layer.line(shape, fill="black", width=5)
            layer.line(shape, fill="#ffe434", width=2)


def illustrate(rgb, point, detail):
    view = Image.fromarray(rgb)
    u, v = point
    if (
        view.mode != "RGB"
        or view.size != (1344, 1344)
        or not (0 <= u < 1344 and 0 <= v < 1344)
    ):
        raise ValueError("Need an on-screen registered source")
    output = Image.new("RGB", (768 if detail else 512, 512), (23, 28, 35))
    output.paste(view.resize((512, 512), Image.Resampling.LANCZOS))
    bracket(output, round(u * 512 / 1344), round(v * 512 / 1344), 17)
    if detail:
        for index, span in enumerate((448, 224)):
            # Center remains fixed even close to an image edge.
            left = u - span // 2
            top = v - span // 2
            tile = view.crop((left, top, left + span, top + span)).resize(
                (256, 256), Image.Resampling.LANCZOS
            )
            bracket(tile, 128, 128, round(45 * 256 / span))
            output.paste(tile, (512, index * 256))
    return output


def packet(words, rgb, point, detail, alias):
    if not words.strip():
        raise ValueError("No user request")
    buf = BytesIO()
    illustrate(rgb, point, detail).save(buf, format="PNG", compress_level=3)
    data = buf.getvalue()
    url = "data:image/png;base64," + b64encode(data).decode("ascii")
    body = dict(
        model=alias,
        temperature=0,
        seed=42,
        max_tokens=4,
        grammar="root ::= [YNX]\n",
        stream=True,
        stream_options={"include_usage": True},
        messages=[
            dict(role="system", content=GUIDE + (EXTRA if detail else "")),
            dict(
                role="user",
                content=[
                    dict(type="image_url", image_url=dict(url=url)),
                    dict(type="text", text="User request: " + words),
                ],
            ),
        ],
    )
    return body, sha256(data).hexdigest()
