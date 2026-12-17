"""Use an image and the public utterance for a small, non-executable action sequence."""

import base64
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import re
from PIL import Image, ImageDraw, ImageFont

from .arm import Blocked
from .readout import legend
from .menu import configure, resolve

SYSTEM = (
    "You control two grippers. Match the user instruction to the objects in the photograph. "
    "The strip below shows a separate close-up of each physical candidate with its black letter tag. "
    "Return only a compact program. H followed by one tag means lift that object at least 10 cm and keep holding it. "
    "T followed by two to four tags means stack them in order from BOTTOM to TOP, then return home. "
    "The first tag stays on the table. If no particular order is given, use U instead of T to allow any order. "
    "For example TBDC leaves B as base, puts D on B then C on D. "
    "Use each tag at most once. If a required object is missing, uncertain, or the requested task is unsupported, output X."
)


@dataclass(frozen=True)
class Program:
    operator: str
    refs: tuple


def parse(text, items):
    if isinstance(text, str) and " " in text:
        text = resolve(text, items)
    if text == "X":
        raise Blocked("Model abstained")
    if not isinstance(text, str) or not re.fullmatch(r"(H[A-L]|[TU][A-L]{2,4})", text):
        raise Blocked("Invalid command")
    refs = tuple(text[1:])
    if len(set(refs)) != len(refs) or not set(refs) <= items.keys():
        raise Blocked("Repeated or unmeasured target")
    return Program(text[0], refs)


def panel(rgb, items):
    source = Image.fromarray(rgb)
    width = 900
    cols = min(len(items), 5)
    height = 160
    canvas = Image.new(
        "RGB", (width, 450 + height * ((len(items) + cols - 1) // cols)), "#dddfe2"
    )
    s = source.crop((5, 48, 635, 363)).resize((width, 450), Image.Resampling.LANCZOS)
    canvas.paste(s)
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype("DejaVuSans-Bold.ttf", 24)
    for k, (key, item) in enumerate(items.items()):
        u, v, w, h = item.box
        r = int(max(w, h) * 0.67 + 2)
        x, y = u + w // 2, v + h // 2
        photo = source.crop((x - r, y - r, x + r, y + r)).resize(
            (148, 148), Image.Resampling.LANCZOS
        )
        col = int((k % cols + 0.5) * width / cols) - 74
        row = 456 + (k // cols) * height
        canvas.paste(photo, (col, row))
        for a, b in (
            (col + 2, row + 2),
            (round((x - 5) * width / 630) - 14, round((v - 48) * width / 630) - 35),
        ):
            draw.rectangle([a, b, a + 29, b + 29], fill=(17, 17, 17), outline="white")
            draw.text((a + 15, b + 15), key, fill="white", font=font, anchor="mm")
    return canvas


def packet(frame, items, words, profile, style="menu"):
    from rua_transfer.serve_models import endpoint

    if not items:
        raise Blocked("No observed candidates")
    buf = BytesIO()
    panel(frame, items).save(buf, format="PNG")
    contents = buf.getvalue()
    image = {
        "type": "image_url",
        "image_url": {
            "url": "data:image/png;base64," + base64.b64encode(contents).decode("ascii")
        },
    }
    grammar = (
        'root ::= "X" | "H" ref | [TU] ref ref ref? ref?\nref ::= '
        + " | ".join('"' + k + '"' for k in items)
        + "\n"
    )
    params = dict(
        model=endpoint(profile)[0],
        messages=[
            dict(role="system", content=SYSTEM),
            dict(
                role="user",
                content=[
                    image,
                    dict(type="text", text=legend(items) + "\nInstruction: " + words),
                ],
            ),
        ],
        temperature=0,
        seed=42,
        max_tokens=14,
        grammar=grammar,
        stream=True,
        stream_options={"include_usage": True},
    )
    if style == "menu":
        configure(params, items, words)
    elif style == "tags":
        params["messages"][1]["content"][-1]["text"] = words
    elif style != "legend":
        raise ValueError("Unsupported display style")
    return params, sha256(contents).hexdigest()


def infer(frame, items, words, profile):
    from rua_stream.decide import complete

    params, image = packet(frame, items, words, profile)
    return dict(image_sha256=image, **complete(params, profile))
