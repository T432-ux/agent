"""Keep physical tracking and language permission distinct in the recorded evidence."""

from hashlib import sha256

from rua_facts.planner import answer
from rua_sighting.readback import agree, operation, state
from .sameness import consistency


def observe(closed, current):
    # This local signal can never authorize a motion by itself. The arm
    # controller additionally checks measured aperture, tilt, displacement
    # and stability on each incoming frame before considering the replies.
    evidence = consistency(closed, current)
    return dict(
        source="wrist_rgb",
        text="held" if evidence["stable"] else "absent",
        closed_sha256=sha256(closed.tobytes()).hexdigest(),
        current_sha256=sha256(current.tobytes()).hexdigest(),
        **evidence,
    )


def decide(closed, current, words, model, *, log=None):
    measured = observe(closed, current)
    receipt = dict(visual=measured)
    previous = 0
    for key, query in (("operation", operation), ("final", state)):
        entry = answer(query(words, model), model, None if log is None else log[key])
        if entry["sent"] < previous:
            raise ValueError("Unordered goal and end-state replies")
        receipt[key] = entry
        previous = entry["end"]
    if log is not None and receipt != log:
        raise ValueError("New wrist or language data in an archived correction")
    return agree(receipt, words), receipt
