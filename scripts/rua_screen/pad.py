"""A clickable raster workstation. Humans and local vision models receive the same pixels."""

from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from control import AXES, BUTTONS, button
from world import HI, LO

SIZE = (1024, 672)
FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
BOLD = FONT.with_name("DejaVuSans-Bold.ttf")
ACTIONS = (*BUTTONS, "done")
KEYS = "ABCDEFGHIJKLMNOP"
PAPER = "#edf1f5"
INK = "#112539"
TEAL = "#006c65"
MUTED = "#53697c"
PAD = "#ffffff"
SEA = "#9ce4ce"


@dataclass(frozen=True)
class Button:
    key: str
    action: str
    box: tuple

    @property
    def center(self):
        x, y, w, h = self.box
        return x + w // 2, y + h // 2


def buttons(seed):
    rng = random.Random(seed)
    keys = list(KEYS)
    rng.shuffle(keys)
    # Preserve familiar +/- pairs but shuffle the axis rows. No stable
    # relation between a key, its row, and the function it will invoke.
    rows = list(zip(ACTIONS[::2], ACTIONS[1::2]))
    rng.shuffle(rows)
    return [
        Button(keys[2 * i + j], action, (627 + j * 194, 128 + i * 61, 184, 52))
        for i, row in enumerate(rows)
        for j, action in enumerate(row)
    ]


def hit(seed, x, y):
    if type(x) is not int or type(y) is not int:
        raise ValueError("Pixel coordinates must be integers")
    for b in buttons(seed):
        lx, ty, w, h = b.box
        if lx <= x < lx + w and ty <= y < ty + h:
            return b
    raise ValueError("No button at this pixel")


def press(state, seed, x, y, count):
    if type(count) is not int or not 1 <= count <= 9:
        raise ValueError("Use 1 to 9 steps")
    item = hit(seed, x, y)
    target = np.array(state, float)
    repeats = count if item.action[-1] in ("+", "-") else 1
    if item.action not in ("done", "stop"):
        for _ in range(repeats):
            target = button(target, item.action)
    if not (
        np.isfinite(target).all() and np.all(target >= LO) and np.all(target <= HI)
    ):
        raise ValueError("Out of range")
    return item, target


@lru_cache(maxsize=32)
def font(size, bold=False):
    return ImageFont.truetype(str(BOLD if bold else FONT), size=size)


def pose(actual):
    return [round(float(v) * 1000) for v in actual[:3]] + [
        round(x) for x in np.degrees(actual[3:6]).tolist()
    ]


def label(action):
    return (
        action.upper()
        if action in ("open", "close", "stop", "done")
        else action[:-1].upper() + " " + action[-1]
    )


def render(shot, wrist, actual, goal, seed, last):
    img = Image.new("RGB", SIZE, PAPER)
    d = ImageDraw.Draw(img)

    def say(x, y, s, size=16, color=INK, bold=False, anchor="lm"):
        d.text((x, y), str(s), fill=color, font=font(size, bold), anchor=anchor)

    def box(x, y, w, h, fill=PAD, r=9):
        d.rounded_rectangle((x, y, x + w - 1, y + h - 1), r, fill)

    box(0, 0, 1024, 56, INK, 0)
    say(22, 28, "Agent-RUA", 24, "white", True)
    say(200, 29, "Manual control   /   Simulation", 16, SEA)
    say(1002, 28, "LOCAL    •    20 Hz", 15, SEA, True, "rm")
    box(18, 72, 590, 339)
    say(32, 95, "OVERHEAD", 15, MUTED, True)
    say(409, 95, "WRIST", 15, MUTED, True)
    canvas = Image.open(BytesIO(shot.labelled())).convert("RGB")
    img.paste(canvas.resize((368, 276), Image.Resampling.LANCZOS), (32, 118))
    img.paste(
        Image.fromarray(wrist).resize((184, 138), Image.Resampling.LANCZOS), (410, 118)
    )
    say(411, 282, "Measured / mm", 15, MUTED, True)
    say(411, 308, "ID       X        Y      TOP", 14, MUTED)
    for i, (ref, r) in enumerate(
        [(k, v) for k, v in shot.regions.items() if v.kind == "piece"][:3]
    ):
        y = 333 + 23 * i
        say(413, y, ref, 16, TEAL, True)
        for x, v in zip((480, 535, 586), (*r.xy, r.z)):
            say(x, y, round(v * 1000), 16, INK, True, "rm")
    box(18, 425, 590, 225)
    say(34, 449, "ARM POSITION", 15, MUTED, True)
    say(590, 449, "mm   /   degrees", 15, MUTED, False, "rm")
    values = pose(actual)
    for i, (axis, value) in enumerate(zip(AXES, values, strict=True)):
        x = 36 + i * 93
        say(x, 482, axis.upper(), 15, MUTED, True)
        say(x, 515, value, 26, INK, True)
    d.line((34, 542, 590, 542), fill="#dde6ef", width=2)
    say(34, 570, "JAW GAP", 14, MUTED, True)
    gap = round((float(actual[-1]) - 0.006) * 2000)
    say(133, 570, f"{gap} mm", 22, TEAL, True)
    say(
        590,
        570,
        "CLOSE requested" if goal[-1] < 0.03 else "OPEN requested",
        17,
        INK,
        True,
        "rm",
    )
    box(32, 597, 562, 37, "#e8f5f4", 6)
    say(46, 615, "Last input", 14, TEAL, True)
    say(574, 615, last or "None", 17, INK, True, "rm")
    say(628, 89, "JOG", 16, MUTED, True)
    say(1001, 89, "15 mm  /  5° per step", 17, INK, True, "rm")
    for b in buttons(seed):
        x, y, w, h = b.box
        fg = {"done": TEAL, "stop": "#a4302b"}.get(b.action, INK)
        box(x, y, w, h)
        box(x + 8, y + 7, 39, 38, fg, 7)
        say(x + 27, y + 26, b.key, 21, "white", True, "mm")
        say(x + 114, y + 26, label(b.action), 19, fg, True, "mm")
    say(627, 636, "Tap once or hold for 2–9 steps.", 16, MUTED)
    stream = BytesIO()
    img.save(stream, "PNG", compress_level=1)
    return stream.getvalue()


def fonts():
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in (FONT, BOLD)}
