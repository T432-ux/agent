"""Translate a relative gesture into a held-placement goal without privileged labels."""

from base64 import b64encode
from io import BytesIO
from hashlib import sha256
import re

from PIL import Image, ImageDraw, ImageFont

from rua_amend.tool import amend
from rua_relative.motion import landmark


TERMS = {"above": "U", "below": "D", "right": "R", "left": "L"}
INVERSE = {"U": "D", "D": "U", "L": "R", "R": "L"}
RELATIVE = (
    "Extract the requested relationship for an object the gripper is holding high. "
    "A separate camera tracker will observe the reference's upcoming slide. "
    "Do not predict its direction. If the user wants the same direction as that motion, "
    "reply same and the distance in centimetres. If the reverse direction, reply opposite "
    "and the distance. If the user cancels, changes objects, asks other actions or is unclear, "
    "reply STOP. Example: 9 cm back against the direction of movement gives opposite 9."
)
DIRECT = (
    "Two overhead images of the reference use the SAME camera crop. "
    "1 on the left is before its motion; 2 on the right is after. "
    "The gripper will place the object it holds relative to the NEW centre. "
    "Read the request and use the reference's observed motion to choose the required side. "
    "Output above for up on the image, below for down, left or right, followed by the distance in centimetres. "
    "If you cannot tell or the request cannot be carried out, output STOP."
)


def crop_pair(tracker):
    shots = (tracker.origin, tracker.ending)
    if None is shots[0] or None is shots[1]:
        raise ValueError("No observed slide")
    p = landmark(shots[0], tracker.part, tracker.near)
    x, y, w, h = p.box
    cx = x + w // 2
    cy = y + h // 2
    out = Image.new("RGB", (416, 234), "#121a22")
    draw = ImageDraw.Draw(out)
    for j, shot in enumerate(shots):
        piece = Image.fromarray(shot.rgb).crop((cx - 64, cy - 64, cx + 64, cy + 64))
        out.paste(
            piece.resize((200, 200), Image.Resampling.BILINEAR), (4 + 208 * j, 30)
        )
        draw.text(
            (104 + 208 * j, 15),
            str(j + 1),
            anchor="mm",
            font=ImageFont.load_default(size=23),
            fill="white",
        )
    buf = BytesIO()
    out.save(buf, format="PNG", compress_level=2)
    return buf.getvalue()


def request(text, alias, tracker=None):
    if tracker is None:
        prompt = RELATIVE
        utterance = text
        options = '("same" | "opposite")'
        fingerprint = None
    else:
        prompt = DIRECT
        rgb = crop_pair(tracker)
        fingerprint = sha256(rgb).hexdigest()
        source = "data:image/png;base64," + b64encode(rgb).decode("ascii")
        utterance = [
            dict(type="image_url", image_url=dict(url=source)),
            dict(type="text", text=text),
        ]
        options = '("above" | "below" | "left" | "right")'
    return dict(
        model=alias,
        messages=[
            dict(role="system", content=prompt),
            dict(role="user", content=utterance),
        ],
        temperature=0,
        seed=42,
        max_tokens=10,
        grammar='root ::= "STOP" | (' + options + ' " " ([89] | [12] [0-9] | "30"))\n',
        stream=True,
        stream_options=dict(include_usage=True),
    ), fingerprint


def bind(program, done, holding, reply, observed, *, images):
    if reply == "STOP":
        return "X"
    if not isinstance(reply, str):
        raise ValueError("No language decision")
    m = re.fullmatch(r"([a-z]+) ([89]|[12][0-9]|30)", reply)
    if not m or observed not in INVERSE:
        raise ValueError("Incomplete signal or edit")
    key = m[1]
    if images:
        if key not in TERMS:
            raise ValueError("Expected a camera direction")
    else:
        if key not in ("same", "opposite"):
            raise ValueError("Expected a relative operator")
        direction = observed if key == "same" else INVERSE[observed]
        key = next(k for k, v in TERMS.items() if v == direction)
    return amend(program, done, holding, key + " " + m[2])
