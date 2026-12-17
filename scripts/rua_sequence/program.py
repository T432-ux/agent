"""A relative placement IR. Only local regions, signed directions and lengths can cross it."""

from dataclasses import asdict, dataclass
import json
import math
import re

import numpy as np

from gpt_g1.agent_contracts import AxisAlignment, MotionRequest
from decide import complete, encode
from serve_models import endpoint

DIRECTIONS = {"R": (1, 0), "L": (-1, 0), "U": (0, 1), "D": (0, -1)}
WORD = r"[A-H][LRUD]\d{3}"
GENERAL = (
    "Control a parallel jaw on a table. Black tags above colored objects belong to this image only. "
    "Use the latest user instruction, keeping unchanged parts of the original. "
    "Coordinates are from above. R=right, L=left, U=up the image, D=down the image. "
    "Each command has one source letter, one direction and three digits in millimeters. "
    "Never substitute a different object. If uncertain, cancelled or missing, answer X."
)
FRESH = (
    " Give TWO commands separated by a comma. The first translates an object relative to itself. "
    "The second puts another object relative to the FIRST object's live position after the move. "
    "For example, BL080,CU135 moves B 80 mm left; C goes exactly 135 mm above the new B, aligned in X. "
    "Match both distances exactly. Output only the program."
)
EDIT = (
    " The first move is already complete and its object is the reference. "
    "The earlier actions are finished. Give ONLY the remaining command, using a CURRENT tag. "
    "For example, AR130 places A on the same row as the reference, 130 mm to its right. "
    "Do not repeat a completed action."
)


@dataclass(frozen=True)
class Term:
    source: str
    direction: str
    amount: int

    def offset(self):
        return np.array(DIRECTIONS[self.direction]) * self.amount * 0.001


def parse(text, labels, remaining=False):
    if text == "X":
        return ()
    if not isinstance(text, str) or not re.fullmatch(
        WORD if remaining else WORD + "," + WORD, text
    ):
        raise ValueError("Invalid program")
    terms = tuple(Term(x[0], x[1], int(x[2:])) for x in text.split(","))
    if len({t.source for t in terms}) != len(terms) or any(
        t.source not in labels or not 65 <= t.amount <= 190 for t in terms
    ):
        raise ValueError(
            "Missing or repeated surface, or offset outside the allowed span"
        )
    return terms


def packet(current, history, words, profile, reference=None):
    """No scenario key, layout, target coordinate, reward or object list is supplied."""
    image, h = encode(current)
    text = []
    if history is not None:
        if history.tick >= current.tick:
            raise ValueError("Invalid history order")
        text.append(
            "Visual displacement over the recent window [right,up] mm by CURRENT tag. "
            "Under 4 mm may be noise. "
            + json.dumps(
                current.changes(history), sort_keys=True, separators=(",", ":")
            )
        )
    if reference is not None:
        text.append(
            "The first object has already been moved. Its CURRENT tag is "
            + reference
            + "."
        )
    text.extend("User: " + q for q in words)
    labels = [k for k, v in current.regions.items() if v.kind == "piece"]
    if not labels:
        raise ValueError("No measured pieces")
    choices = " | ".join(json.dumps(k) for k in labels)
    fmt = "term" if reference is not None else 'term "," term'
    grammar = (
        'root ::= "X" | '
        + fmt
        + "\nterm ::= ref [LRUD] [0-1] [0-9] [0-9]\nref ::= "
        + choices
        + "\n"
    )
    params = dict(
        model=endpoint(profile)[0],
        messages=[
            dict(
                role="system",
                content=GENERAL + (EDIT if reference is not None else FRESH),
            ),
            dict(
                role="user", content=[image, {"type": "text", "text": "\n".join(text)}]
            ),
        ],
        temperature=0,
        seed=42,
        max_tokens=22,
        grammar=grammar,
        stream=True,
        stream_options={"include_usage": True},
    )
    return params, dict(
        tick=current.tick,
        history=None if history is None else history.tick,
        words=list(words),
        reference=reference,
        image_sha256=h,
        notes=text,
        keys=labels,
    )


def infer(current, history, words, profile, reference=None):
    params, meta = packet(current, history, words, profile, reference)
    return dict(**meta, **complete(params, profile))


def current_ref(shot, original):
    obj = shot.match(original)
    if (
        obj is None
        or abs(obj.z - original.z) > 0.009
        or abs(obj.width - original.width) > 0.010
        or abs(obj.length - original.length) > 0.012
    ):
        raise ValueError("No unambiguous surface in this observation")
    return next(k for k, o in shot.regions.items() if o is obj)


def compile_motion(shot, src, term, relative=None):
    """Instantiate the existing G1 motion contract from the CURRENT measurements."""
    item = shot.regions[src]
    if item.kind != "piece" or current_ref(shot, item) != src:
        raise ValueError("Non-unique source")
    anchor = item if relative is None else shot.regions[relative]
    if relative is not None and (
        relative == src or current_ref(shot, anchor) != relative
    ):
        raise ValueError("Non-unique or repeated reference")
    goal = np.asarray(anchor.xy) + term.offset()
    if np.max(np.abs(goal) / [0.29, 0.222]) > 1:
        raise ValueError("Placement outside the table work area")
    if any(
        k != src
        and math.dist(o.xy, goal) < max(0.081, 0.5 * (item.length + o.length) + 0.03)
        for k, o in shot.regions.items()
    ):
        raise ValueError("Measured landing area occupied")
    delta = np.rint((goal - item.xy) * 1000).astype(int)
    if not (50 <= np.linalg.norm(delta) and np.abs(delta).max() <= 300):
        raise ValueError("Invalid transfer range")
    normal = 1 if term.direction in "LR" else 0
    moves = []
    align = []
    points = []
    pt = np.array(item.xy)
    for i in (normal, 1 - normal):
        if not delta[i]:
            continue
        step = [0, 0, 0]
        step[i] = int(delta[i])
        moves.append(tuple(step))
        pt[i] += delta[i] * 0.001
        points.append(pt.copy())
        if relative is not None and i == normal:
            align.append(AxisAlignment(len(moves), "xy"[i], relative))
    request = MotionRequest(src, f"frame{shot.tick}", tuple(moves), tuple(align))
    return dict(
        request=asdict(request),
        term=asdict(term),
        relative=relative,
        goal=pt.tolist(),
        path=[p.tolist() for p in points],
    )
