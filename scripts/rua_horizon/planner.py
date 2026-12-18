"""Bind the user's last transfer independently of the contact permission.

Repeated visits to the same piece are represented as separate events. Position
names come from visible geometry. Neither request sees the other's answer.
"""

from hashlib import sha256
from pathlib import Path

from rua_pact import planner as pact
from rua_facts import planner as facts

PARENT = "e2b0219cbd05c0a77d7d79c8f305d551836c6e946d9968a4e1539f66b52ac67f"
if sha256(Path(pact.__file__).read_bytes()).hexdigest() != PARENT:
    raise RuntimeError("Unregistered contract compiler")


def routes(board):
    names = facts.objects(board)
    if len(names) != 2 or len(board.pads) != 3:
        return {}
    # Derive every offered path from the visible vacancy. Never generate a
    # phantom move, assume an initial pad order or attach a fixed answer ID.
    paths = {}
    for label, options in facts.cards(board).items():
        for option in options:
            identity = " ".join(names[m.item] for m in option.moves)
            if identity in paths:
                raise ValueError("Ambiguous occupancy")
            paths[identity] = label, option
    return paths


def proposed(board, words, model):
    ids = sorted(routes(board), key=lambda s: (-len(s.split()), s))
    return facts.packet(
        model,
        "Translate the ENTIRE instruction into the ordered list of blocks to move. "
        "Each move goes to the sole currently empty mat. Names refer to the original blocks, "
        "not arms. An exchange moves THREE times: first block, second block, first block again. "
        "A temporarily parked block is still the first block. Use two moves only when the user "
        "requests a partial rearrangement and leaves the temporary block on the spare mat. "
        "For a single move, 'the other' means the opposite of the block kept still. "
        "If either order is allowed choose one. Include all repeated moves. "
        "Mark taps as each, once at the end, or never when absent or forbidden. "
        "Reject ambiguous, contradictory or unsupported requests.",
        words,
        '"Move: " '
        + facts.enum(ids + ["reject"])
        + ' ". Press: " ("each" | "once" | "never")',
    )


def terminal(board, words, model):
    # A deliberately different question. No plan, labels or earlier replies.
    return facts.packet(
        model,
        "Read through the very last instruction. At the END what happens to the spare mat, "
        "the mat that was originally empty? In a completed exchange it must be EMPTY, "
        "even if the request spells out individual transfers. If an object was left there, "
        "it is OCCUPIED. Return unknown if not clear. Also give the FIRST block explicitly "
        "required to move. Return free if the order of a swap is not specified. "
        "Always use the original block names, not the destination or robot arm.",
        words,
        '"Spare: " ("empty" | "occupied" | "unknown") ". First: " '
        + facts.enum(["free", *facts.objects(board), "unknown"]),
    )


def compile_readings(board, words, motion, rules, final=None):
    if (
        pact.veto(words)
        or not motion.startswith("Move: ")
        or not rules.startswith("Keep: ")
    ):
        return None
    order, mode = motion[6:].split(". Press: ")
    if order == "reject":
        return None
    label, option = routes(board)[order]
    start = order.split()[0]
    if len(option.moves) > 1:
        if final is None or not final.startswith("Spare: "):
            return None
        free, first = final[7:].split(". First: ")
        (spare,) = set(range(len(board.pads))) - set(board.state)
        truth = "occupied" if spare in option.final else "empty"
        if free != truth or first not in (start, "free"):
            return None
    plan = facts.compile_readings(
        board, words, f"Goal: {label}. Press: {mode}", rules, "First: " + start
    )
    if plan is not None and (
        plan.moves != option.moves or plan.positions != option.final
    ):
        raise ValueError("Inconsistent identity")
    return plan


def decide(rgb, board, words, model, log=None, *, revoked=lambda: False):
    if pact.veto(words) or not routes(board):
        return None, {}
    replies = {}
    for key, fn in (("motion", proposed), ("scope", pact.checks), ("final", terminal)):
        if revoked():
            return None, replies
        if key == "final":
            order = replies["motion"]["text"][6:].split(". Press: ")[0]
            if len(order.split()) < 2:
                break
        result = facts.answer(
            fn(board, words, model), model, None if log is None else log[key]
        )
        if any(r["end"] > result["sent"] for r in replies.values()):
            raise ValueError("Calls out of order")
        replies[key] = result
    return compile_readings(
        board,
        words,
        replies["motion"]["text"],
        replies["scope"]["text"],
        replies.get("final", {}).get("text"),
    ), replies
