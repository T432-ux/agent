"""A compact, current-image source and receiver decision constrained to visible rims."""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from decide import complete
from serve_models import endpoint
from servo import Refusal

SYSTEM = (
    "Choose the correct objects in the tabletop photograph. Each detected circular opening has one black letter at its center. "
    "There may be visually identical objects on different supports. Use the spatial relation in the request and look at what each object is sitting on. "
    "Report exactly two letters in order: first the vessel you will pick up, then the receiving surface. "
    "X means a required object is missing, ambiguous, or unsupported. Return only X or two different letters."
)


def marked(frame, items):
    src = Image.fromarray(frame.rgb)
    canvas = src.resize((896, 896), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype("DejaVuSans-Bold.ttf", 21)
    for k, v in items.items():
        x, y = np.rint(np.array(v.pixel) * 896 / src.width).astype(int)
        draw.ellipse(
            [x - 14, y - 14, x + 14, y + 14], fill="#101215", outline="white", width=2
        )
        draw.text((x, y), k, font=font, fill="white", anchor="mm")
    return canvas


def packet(frame, table, items, language, profile, mode):
    if mode not in ("image", "metric"):
        raise ValueError("Unknown visual input")
    if len(items) < 2:
        raise Refusal("Fewer than two surfaces")
    buf = BytesIO()
    marked(frame, items).save(buf, format="PNG")
    data = buf.getvalue()
    url = "data:image/png;base64," + b64encode(data).decode()
    notes = []
    if mode == "metric":
        lines = []
        for k, v in items.items():
            row = tuple(
                round(1000 * x)
                for x in (v.xy[1], -v.xy[0], v.top - table, v.basin - table, v.radius)
            )
            lines.append(k + " " + str(row))
        notes.append(
            "Approximate observed millimeters for each tag (right of table center, away from camera, rim height, floor inside, radius). The bare table is height zero.\n"
            + "\n".join(lines)
        )
    text = "\n".join([*notes, language])
    body = dict(
        model=endpoint(profile)[0],
        messages=[
            dict(role="system", content=SYSTEM),
            dict(
                role="user",
                content=[
                    dict(type="image_url", image_url=dict(url=url)),
                    dict(type="text", text=text),
                ],
            ),
        ],
        temperature=0,
        seed=42,
        max_tokens=6,
        grammar='root ::= "X" | label label\nlabel ::= '
        + " | ".join(json.dumps(k) for k in items)
        + "\n",
        stream=True,
        stream_options={"include_usage": True},
    )
    return body, dict(
        image_sha256=sha256(data).hexdigest(),
        notes=notes,
        keys=list(items),
        step=frame.step,
    )


def infer(frame, table, items, language, profile, mode):
    body, meta = packet(frame, table, items, language, profile, mode)
    return dict(**meta, **complete(body, profile))


def selection(text, items):
    if text == "X":
        return None
    if (
        not isinstance(text, str)
        or len(text) != 2
        or len(set(text)) != 2
        or not set(text) <= items.keys()
    ):
        raise Refusal("An explicit and distinct source and destination are required")
    return tuple(items[k] for k in text)


def match(items, chosen):
    """New visual label after an interruption or while a model was responding."""
    found = [
        (k, s)
        for k, s in items.items()
        if abs(s.radius - chosen.radius) < 0.005
        and abs(s.top - chosen.top) < 0.009
        and math.dist(s.xy, chosen.xy) < 0.009
    ]
    if len(found) != 1:
        raise Refusal("Could not rebind the selected surface")
    return found[0]
