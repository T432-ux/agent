"""One image and one bounded, non-executable series of commands using image-local tags."""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
import math
import re
from PIL import Image, ImageDraw, ImageFont

from catalog import pixel
from decide import complete
from serve_models import endpoint
from servo import Refusal

GUIDE = (
    "Choose a program of 1 to 3 operations using the region tags in the picture. "
    "Each tag refers to the same physical part throughout the program. "
    "The front of an object is toward the bottom of the image. "
    "A pull is a sliding handle; each drawer is identified by its own pull. "
    "A plane is an exposed support; a tab can be turned; a rim is the lip of a vessel. "
    "Oa opens the drawer at pull a. Ca closes it. Ta turns tab a on. Fa turns tab a off. "
    "Gab picks up a and places it ON b. Iab places a IN b; for a drawer b must be the tag of its pull. "
    "Lab and Rab put a on the table to the left and right of b respectively. "
    "Pab pushes a along the table to the FRONT of b. "
    "Substitute only capital letters from the image for a and b. Separate successive operations by dots. "
    "For example, opening drawer H then putting Q in it is OH.IQH. "
    "Select all requested actions in order. If the request is ambiguous or cannot be expressed, return X."
)


def parse(text, items):
    if text == "X":
        return ()
    if not isinstance(text, str) or not re.fullmatch(
        r"[A-Z]{2,3}(?:\.[A-Z]{2,3}){0,2}", text
    ):
        raise Refusal("Malformed action sequence")
    result = []
    for cmd in text.split("."):
        expected = 2 if cmd[0] in "OCTF" else 3 if cmd[0] in "GILRP" else 0
        if (
            len(cmd) != expected
            or any(k not in items for k in cmd[1:])
            or len(set(cmd[1:])) != expected - 1
        ):
            raise Refusal("Invalid or repeated reference")
        result.append(cmd)
    return tuple(result)


def picture(frame, scene):
    if frame.step != scene.step:
        raise Refusal("Tag exposure mismatch")
    size = 896
    img = Image.fromarray(frame.rgb).resize((size, size), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype("DejaVuSans-Bold.ttf", 20)
    seen = []
    for k, f in scene.items.items():
        u, v = (round(t * size / frame.rgb.shape[0]) for t in pixel(frame, f))
        options = [
            (u + dx, v + dy)
            for dx, dy in [
                (0, 0),
                (-32, 0),
                (32, 0),
                (0, -34),
                (0, 34),
                (-34, -34),
                (34, -34),
            ]
        ]
        at = None
        for x, y in options:
            x, y = max(17, min(size - 17, x)), max(17, min(size - 17, y))
            if all(math.dist((x, y), p) > 33 for p in seen):
                at = (x, y)
                break
        if at is None:
            raise Refusal("Tags would overlap")
        x, y = at
        draw.line([(u, v), at], fill="#ffdd5e", width=3)
        draw.ellipse(
            [x - 14, y - 14, x + 14, y + 14], fill="#131416", outline="white", width=2
        )
        draw.text(at, k, font=font, fill="white", anchor="mm")
        seen.append(at)
    return img


def packet(frame, scene, words, profile, mode):
    if mode not in ("metric", "image"):
        raise ValueError("Unsupported packet")
    buf = BytesIO()
    picture(frame, scene).save(buf, format="PNG")
    data = buf.getvalue()
    notes = []
    if mode == "metric":
        notes.append(
            "Measured tag, form, right, back, height above table, long span, short span (mm)."
        )
        for k, f in scene.items.items():
            dims = [
                round(t * 1000)
                for t in [f.xy[1], -f.xy[0], f.top - scene.table, f.length, f.width]
            ]
            notes.append(k + " " + f.form + " " + " ".join(map(str, dims)))
    grammar = (
        'root ::= "X" | act ("." act)? ("." act)?\n'
        "act ::= [OCTF] ref | [GILRP] ref ref\n"
        "ref ::= " + " | ".join(json.dumps(k) for k in scene.items) + "\n"
    )
    image = dict(
        type="image_url",
        image_url=dict(url="data:image/png;base64," + b64encode(data).decode()),
    )
    body = dict(
        model=endpoint(profile)[0],
        messages=[
            dict(role="system", content=GUIDE),
            dict(
                role="user",
                content=[image, dict(type="text", text="\n".join([*notes, words]))],
            ),
        ],
        temperature=0,
        seed=42,
        max_tokens=18,
        grammar=grammar,
        stream=True,
        stream_options={"include_usage": True},
    )
    return body, dict(
        image_sha256=sha256(data).hexdigest(), notes=notes, step=frame.step
    )


def infer(frame, scene, words, profile, mode):
    body, detail = packet(frame, scene, words, profile, mode)
    return {**detail, **complete(body, profile)}
