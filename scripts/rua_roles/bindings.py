"""A second, independent visual reading of both ends of the operation."""

from hashlib import sha256
import json

from catalog import bind
from commands import parse
from rua_cue.panel import survey, paint, query, subject, OPS_BY_CODE
from rua_palette.controls import affordances
from servo import Refusal

ARMS = ("direct", "gate", "repair")
TASK = (
    "Read the request and point to both ends of its ONE object transfer. "
    "First letter: the object the hand should physically carry or push. "
    "Second letter: its destination or the object used as the reference for the new location. "
    "Use a drawer handle to refer to the drawer. For a stack put the moving item first and the supporting item second. "
    "The front is at the bottom of the photo. Follow each thin line from its tag to its dot. "
    "A dot marks a visible observation and does not guarantee the hand can move that part. "
    "Do not substitute a nearby object. If either is missing, ambiguous, canceled, or not a single transfer, return X. "
    "Reply with just two different offered letters in that order, or X."
)


def prompt(frame, hand, scene, words, alias):
    points = survey(frame, hand, scene)
    if len(points) < 2:
        raise ValueError("Not enough distinct observations")
    img = paint(frame.rgb, points)
    keys = tuple(points)
    packet = query(img, words, keys, alias)
    packet["messages"][0]["content"] = TASK
    pairs = [a + b for a in keys for b in keys if a != b]
    packet["grammar"] = (
        "root ::= " + " | ".join(json.dumps(k) for k in [*pairs, "X"]) + "\n"
    )
    packet["max_tokens"] = 6
    return packet, dict(
        photo=sha256(img).hexdigest(), points={k: v.dump() for k, v in points.items()}
    )


def revise(code, selection, scene, now):
    original = subject(code)
    if not original:
        raise Refusal("No single transfer")
    if selection == "X":
        raise Refusal("No unambiguous transfer")
    if len(selection) != 2 or selection[0] == selection[1]:
        raise Refusal("Two different observations required")
    op = OPS_BY_CODE[original[0]]
    menu = affordances(scene.items, scene.table)
    if op not in menu or any(
        k not in pool for k, pool in zip(selection, menu[op], strict=True)
    ):
        raise Refusal("Observation is not available for this role")
    remaining = {k for c in code.split(".") if c != original for k in c[1:]}
    for before, after in zip(original[1:], selection, strict=True):
        if before != after and (before in remaining or after in remaining):
            raise Refusal("Cannot silently change a shared reference")
    amended = ".".join(
        original[0] + selection if x == original else x for x in code.split(".")
    )
    steps = parse(amended, scene.items)
    if now is None:
        raise Refusal("Could not renew the observations")
    mapping = {}
    for k in sorted({x for c in steps for x in c[1:]}):
        mapping[k] = bind(now, scene.items[k], radius=0.009)[0]
    if len(mapping) != len(set(mapping.values())):
        raise Refusal("Several tags now identify one feature")
    current = affordances(now.items, now.table)
    for step in steps:
        name = OPS_BY_CODE[step[0]]
        if name not in current or any(
            mapping[k] not in pool
            for k, pool in zip(step[1:], current[name], strict=True)
        ):
            raise Refusal("Role no longer available")
    return amended, mapping


def decision(arm, code, revised):
    if arm == "direct":
        return code
    if arm == "gate":
        return code if code == revised else None
    if arm == "repair":
        return revised
    raise ValueError("Unknown physical comparison")
