"""Compare the same part of the two actual wrist frames with no goal in view."""

import numpy as np
from rua_dojo.arm import Blocked
from rua_facts import planner as language
from rua_panel.menu import packet
from rua_sighting.readback import agree, operation, state


def visual(closed, current, model):
    if any(p.shape != (480, 640, 3) or p.dtype != np.uint8 for p in (closed, current)):
        raise Blocked("Uncalibrated wrist pair")
    # Same calibrated columns on both sides. No overlays and no ground truth.
    joined = np.concatenate([v[:, 160:480] for v in (closed, current)], axis=1)
    body, digest = packet(
        joined,
        "Compare the left half with the right half. Is the large block at the bottom of the left half also visible at the same size and position in the right half?",
        model,
    )
    body["messages"][0]["content"] = (
        "These are two cropped photographs taken by the SAME gripper camera at different times. "
        "LEFT half is a known grip. RIGHT half is now. "
        "Ignore the tabletop and anything in the background. Look at the foreground between the fingers. "
        "Answer held for a close match in size, colour and position of the large foreground cube in both halves. "
        "Answer absent if its place on the right is empty, or if the right cube is small or far away."
    )
    body.update(grammar='root ::= "held" | "absent"\n', max_tokens=6)
    return body, digest


def decide(closed, current, words, model, *, log=None):
    body, pair = visual(closed, current, model)
    receipt = {}
    previous = 0
    for key, request in (
        ("visual", body),
        ("operation", operation(words, model)),
        ("final", state(words, model)),
    ):
        reply = language.answer(request, model, None if log is None else log[key])
        if reply["sent"] < previous:
            raise ValueError("Overlapping amendment questions")
        receipt[key] = reply
        previous = reply["end"]
    receipt["images"] = pair
    if log is not None and receipt != log:
        raise ValueError("Frame pair or text changed")
    return agree(receipt, words), receipt
