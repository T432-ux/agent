"""Narrow, pause-by-default edits for the placement already in flight."""

import re
from dataclasses import replace
from rua_relative.plan import parse

DIRECTION = {"right": "R", "left": "L", "above": "U", "below": "D"}
SYSTEM = (
    "The gripper is holding an object high. The original motion is already suspended. "
    "The only available edit changes its destination relative to the SAME reference. "
    "Read just the latest message. If asked to pause, wait, cancel, stop, or keep holding, "
    "reply STOP. Only if given an explicit direction and a distance in centimetres for that "
    "same held object and reference, give the new direction then the number. "
    "Use right, left, above for up, below for down. If an object or reference is changed, "
    "a different action is requested, information is missing, or uncertain, reply WAIT."
)


def request(edit, alias):
    return dict(
        model=alias,
        messages=[dict(role="system", content=SYSTEM), dict(role="user", content=edit)],
        temperature=0,
        seed=42,
        max_tokens=10,
        grammar='root ::= "STOP" | "WAIT" | (("right" | "left" | "above" | "below") " " ([89] | [12] [0-9] | "30"))\n',
        stream=True,
        stream_options=dict(include_usage=True),
    )


def amend(program, done, held, word):
    if word == "STOP":
        return "X"
    if word == "WAIT" or not held or not 0 <= done < len(program):
        raise ValueError("No explicit authorized change")
    if not isinstance(word, str):
        raise ValueError("Invalid amendment")
    m = re.fullmatch(r"(right|left|above|below) ([89]|[12][0-9]|30)", word)
    if not m:
        raise ValueError("Unsupported amendment")
    original = program[done]
    if original.origin == original.piece:
        raise ValueError("Missing external reference")
    next_move = replace(original, direction=DIRECTION[m[1]], cm=int(m[2]))
    return "".join(v.key() for v in (*program[:done], next_move, *program[done + 1 :]))


def require_change(program, completed, text, labels):
    """A repeated program is not a positive instruction to resume."""
    proposed = parse(text, labels)
    if not proposed:
        return
    if not 0 <= completed < len(program) or len(program) != len(proposed):
        raise ValueError("Different plan length")
    for i, (old, new) in enumerate(zip(program, proposed, strict=True)):
        if i == completed:
            if old == new:
                raise ValueError("Interrupted movement unchanged")
            if (new.piece, new.origin) != (old.piece, old.origin):
                raise ValueError("Not the same subject and reference")
        elif old != new:
            raise ValueError("Out-of-scope edit")


def apply(arm, tick, epoch, text):
    """Only the latest instruction can authorize a change to the current goal."""
    if arm.done or epoch != arm.epoch or arm.state != "waiting":
        arm.accept(tick, epoch, "")
        return ""
    arm.tick = tick
    try:
        code = amend(arm.program, arm.progress, arm.holding, text)
        require_change(arm.program, arm.progress, code, arm.original)
    except ValueError as exc:
        arm.stop(exc)
        return ""
    arm.accept(tick, epoch, code)
    return code
