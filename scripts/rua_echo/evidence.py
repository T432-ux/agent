"""Independent visual history and speech decisions. No timed cue or task data."""

from base64 import b64encode
from collections import deque
from hashlib import sha256
from io import BytesIO
from math import dist
from statistics import median
import re

from PIL import Image, ImageDraw, ImageFont

from rua_amend.tool import amend, require_change
from rua_compass.track import direction
from rua_relative.motion import landmark, Unclear

KINDS = ("ends", "film", "track")
VISUAL = (
    "The gripper is holding an object. Listen to the most recent Mandarin transcript. "
    "It may ask for a new placement relative to a reference, following the FIRST or LAST motion of that reference. "
    "The overhead photos are in chronological order, left to right. They share one fixed crop. "
    "The reference starts at the centre of the first photo. Empty slots are unavailable. "
    "A single slide can be both first and last. The reference can move more than once. "
    "Use above for up on screen, below for down, left or right. "
    "Choose the side of its NEW centre and distance in centimetres. "
    "If canceled, unclear, missing evidence or not a placement, reply STOP."
)
LANGUAGE = (
    "The gripper is holding one object. Read the latest Mandarin transcript. "
    "The user may direct placement relative to a reference's new centre by referring to its motion. "
    "Return first for the direction it moved on its FIRST slide, last for its LAST slide, then a distance in centimetres. "
    "A separate camera measures the directions. Never predict those directions yourself. "
    "If canceled, unclear, asking to pause, changing object or missing the distance or reference event, reply STOP."
)
LABELS = {"R": "right", "L": "left", "U": "above", "D": "below"}


class History:
    def __init__(self, part, near):
        self.part = part
        self.near = near
        self.initial = None
        self.samples = deque(maxlen=3)
        self.base = None
        self.slides = []
        self.observations = []
        self.images = []

    def add(self, shot):
        if self.observations and self.observations[-1]["tick"] + 1 != shot.tick:
            raise ValueError("Expected a consecutive stream")
        record = dict(tick=shot.tick, image=shot.fingerprint, xy=None)
        self.observations.append(record)
        try:
            piece = landmark(shot, self.part, self.near)
        except Unclear:
            self.samples.clear()
            if self.initial is not None:
                self.images.append(self.crop(shot))
            return None
        if self.initial is None:
            x, y, w, h = piece.box
            self.initial = (x + w // 2, y + h // 2)
        self.images.append(self.crop(shot))
        record["xy"] = list(piece.xy)
        self.samples.append(piece.xy)
        if (
            len(self.samples) != 3
            or max(dist(x, y) for x in self.samples for y in self.samples) > 0.003
        ):
            return None
        xy = tuple(median(col) for col in zip(*self.samples))
        if self.base is None:
            if dist(xy, self.near) > 0.008:
                return None
            self.base = xy
        if dist(xy, self.base) >= 0.017:
            delta = tuple(y - x for x, y in zip(self.base, xy, strict=True))
            try:
                sense = direction(delta)
            except ValueError:
                return None
            self.slides.append(dict(tick=shot.tick, direction=sense, delta=list(delta)))
            self.base = xy
        return xy

    def crop(self, shot):
        x, y = self.initial
        return Image.fromarray(shot.rgb).crop((x - 70, y - 70, x + 70, y + 70))

    def strip(self, kind):
        if len(self.images) < 5:
            raise ValueError("Insufficient temporal observations")
        panel = Image.new("RGB", (800, 190), "#18222a")
        draw = ImageDraw.Draw(panel)
        face = ImageFont.load_default(size=17)
        selected = []
        for j in range(5):
            i = round((len(self.images) - 1) * j / 4)
            if kind == "ends" and j not in (0, 4):
                selected.append(None)
                continue
            img = self.images[i].resize((156, 156), Image.Resampling.BILINEAR)
            panel.paste(img, (2 + 160 * j, 32))
            draw.text((80 + 160 * j, 15), str(i), fill="white", font=face, anchor="mm")
            selected.append(i)
        f = BytesIO()
        panel.save(f, format="PNG", compress_level=2)
        return f.getvalue(), selected


def prompt(kind, history, utterance, alias):
    if kind not in KINDS:
        raise ValueError("Unsupported display")
    observed = None
    indices = None
    content = utterance
    field = '("first" | "last")'
    if kind != "track":
        img, indices = history.strip(kind)
        observed = sha256(img).hexdigest()
        source = "data:image/png;base64," + b64encode(img).decode("ascii")
        content = [
            dict(type="image_url", image_url=dict(url=source)),
            dict(type="text", text=utterance),
        ]
        field = '("above" | "below" | "left" | "right")'
    return (
        dict(
            model=alias,
            messages=[
                dict(role="system", content=LANGUAGE if kind == "track" else VISUAL),
                dict(role="user", content=content),
            ],
            grammar='root ::= "STOP" | ('
            + field
            + ' " " ([89] | [12] [0-9] | "30"))\n',
            temperature=0,
            seed=42,
            max_tokens=10,
            stream=True,
            stream_options=dict(include_usage=True),
        ),
        observed,
        indices,
    )


def apply(arm, kind, reply, slides):
    if reply == "STOP":
        return "X"
    if kind == "track":
        pick = re.fullmatch("(first|last) ([89]|[12][0-9]|30)", reply)
        if not pick or not slides:
            raise ValueError("No supported reference motion")
        event = slides[0 if pick[1] == "first" else -1]
        reply = LABELS[event["direction"]] + " " + pick[2]
    code = amend(arm.program, arm.progress, arm.holding, reply)
    require_change(arm.program, arm.progress, code, arm.original)
    return code
