"""Think on the interruption frame. No device or simulator access in the worker."""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
import math
from time import monotonic_ns

import numpy as np
from PIL import Image

from rua_dojo.agent import serial
from rua_dojo.arm import Blocked
from rua_dojo.consistency import validate
from rua_dojo.intent import Program, panel
from rua_dojo.readout import swatch
from rua_dojo_follow.agent import Controller
from rua_dojo_follow.controls import packet
from rua_dojo_follow.photometry import detect, highlights
from rua_runs import store

DISPLAYS = ("full", "small")


def request(rgb, items, words, profile, display, style):
    body, image = packet(rgb, items, words, profile, style=style)
    if display == "full":
        return body, image
    if display != "small":
        raise ValueError("Unsupported display")
    # Preserve the full composition and the labelled crop of every part.
    picture = panel(rgb, items)
    picture.thumbnail((384, 384), Image.Resampling.LANCZOS)
    buf = BytesIO()
    picture.save(buf, format="PNG")
    pixels = buf.getvalue()
    body["messages"][1]["content"][0]["image_url"]["url"] = (
        "data:image/png;base64," + b64encode(pixels).decode("ascii")
    )
    return body, sha256(pixels).hexdigest()


def decide(rgb, words, model, display, *, sample=None):
    """Single snapshot and the live words. An explicit decline ends the attempt."""
    if sample is None:
        from rua_stream.decide import complete as sample

    def query(image, items, text, profile, style="menu"):
        body, key = request(image, items, text, profile, display, style)
        q = sample(body, profile)
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        if sha256(payload).hexdigest() != q["request_sha256"]:
            raise ValueError("Request changed")
        return dict(image_sha256=key, **q)

    def review(*a):
        return query(*a, style="review")

    c = Controller(model, None, decide=query, reconsider=review)
    c.instruction = words
    c.notes = []
    result = dict(
        words=words,
        photo=sha256(rgb.tobytes()).hexdigest(),
        display=display,
        measurements={},
        proposal=None,
        reason=None,
        notes=c.notes,
    )
    try:
        items = detect(highlights(rgb))
        result["measurements"] = {k: p.dump() for k, p in items.items()}
        p = c.program(rgb, items)
        result["proposal"] = dict(operator=p.operator, refs=list(p.refs))
    except Blocked as exc:
        result["reason"] = str(exc)
    return json.loads(json.dumps(result, default=serial, allow_nan=False))


def worker(folder, tick, image, words, release, display):
    """Write the late answer even when all execution rights have been revoked."""
    start = monotonic_ns()
    with (folder / "change.npy").open("xb") as f:
        np.save(f, image, allow_pickle=False)
    result = decide(image, words, release, display)
    result.update(tick=tick, started=start, ready=monotonic_ns())
    temp = folder / "reply.tmp"
    store(temp, result)
    temp.rename(folder / "reply.json")
    return result


def match(result, words, items):
    """A button is tied to physical evidence, never to the old letter."""
    if result["words"] != words:
        raise Blocked("Reply for a different instruction")
    if not result["proposal"]:
        raise Blocked(result["reason"] or "No revised action")
    candidate = result["proposal"]
    bound = []
    for old in candidate["refs"]:
        p = result["measurements"][old]
        found = [
            k
            for k, a in items.items()
            if swatch(a.hue) == swatch(p["hue"])
            and math.dist(p["xy"], a.xy) <= 0.015
            and abs(p["width"] - a.width) <= 0.013
            and abs(p["height"] - a.height) <= 0.015
        ]
        if len(found) != 1 or found[0] in bound:
            raise Blocked("No unique fresh match for changed selection")
        bound.extend(found)
    return validate(Program(candidate["operator"], tuple(bound)), items, words)


class Commit(Controller):
    """Observe again when both the response and a fresh home frame are available."""

    def __init__(self, release, folder, result):
        super().__init__(release, folder)
        self.result = result

    def program(self, rgb, items):
        p = match(self.result, self.instruction, items)
        self.mark(
            "rebound", photo=self.result["photo"], operation=p.operator, refs=p.refs
        )
        return p
