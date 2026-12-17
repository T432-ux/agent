"""A bounded press-and-release program over frame-local labels."""

import base64
from hashlib import sha256
from io import BytesIO
import re
from PIL import Image, ImageDraw, ImageFont

from rua_dojo.arm import Blocked

SYSTEM = (
    "Decide the complete operation from the camera and instruction. The black letter tags immediately below circular controls are temporary robot UI keys. "
    "For a sequence of button presses type the key and a single digit giving its exact repetition count. "
    "Each repetition is one full press and release. Use spaces between groups. Follow the requested order, including confirmations, and read any visible numbers upright. "
    "One press is a count of 1. A key may be reused. For example D3 F1 means press D three times and then F once. The arms return automatically. "
    "Choose M to use the other tools for holding, stacking or sliding objects instead. "
    "Choose X if the instruction is unsupported, the sequence needs other actions, or any key or number is uncertain. Return only the program."
)


def parse(text, items):
    if text == "X":
        raise Blocked("Model declined")
    if text == "M":
        return []
    if type(text) is not str or not re.fullmatch(
        r"[A-J][1-9](?: [A-J][1-9]){0,7}", text
    ):
        raise Blocked("Invalid button program")
    seq = [(t[0], int(t[1])) for t in text.split(" ")]
    if sum(v for _, v in seq) > 24 or any(k not in items for k, v in seq):
        raise Blocked("Unknown control or too many repetitions")
    return seq


def panel(rgb, items):
    photo = (
        Image.fromarray(rgb)
        .crop((10, 47, 630, 408))
        .resize((1240, 722), Image.Resampling.LANCZOS)
    )
    draw = ImageDraw.Draw(photo)
    font = ImageFont.truetype("DejaVuSans-Bold.ttf", 25)
    for k, s in items.items():
        x, y, w, h = s.box
        u, v = round((x + w / 2 - 10) * 2), round((y + h - 47) * 2 + 21)
        draw.rounded_rectangle(
            [u - 17, v - 17, u + 17, v + 17],
            4,
            fill="#111111",
            outline="white",
            width=2,
        )
        draw.text((u, v), k, font=font, fill="white", anchor="mm")
    return photo


def packet(rgb, items, words, model):
    from rua_transfer.serve_models import endpoint

    stream = BytesIO()
    panel(rgb, items).save(stream, format="PNG")
    raw = stream.getvalue()
    media = dict(
        type="image_url",
        image_url=dict(
            url="data:image/png;base64," + base64.b64encode(raw).decode("ascii")
        ),
    )
    grammar = 'root ::= "M" | "X"'
    if items:
        grammar += ' | tap (" " tap){0,7}\ntap ::= [' + "".join(items) + "] [1-9]"
    body = dict(
        model=endpoint(model)[0],
        messages=[
            dict(role="system", content=SYSTEM),
            dict(role="user", content=[media, dict(type="text", text=words)]),
        ],
        temperature=0,
        seed=42,
        max_tokens=34,
        grammar=grammar + "\n",
        stream=True,
        stream_options=dict(include_usage=True),
    )
    return body, sha256(raw).hexdigest()


def choose(rgb, items, words, model):
    from rua_stream.decide import complete

    body, picture = packet(rgb, items, words, model)
    return dict(image_sha256=picture, **complete(body, model))
