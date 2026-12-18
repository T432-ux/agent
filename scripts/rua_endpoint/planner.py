"""A complete exchange and a partial sequence have different final vacancies."""

from hashlib import sha256
from pathlib import Path

from rua_facts import planner as facts
from rua_horizon import planner as horizon
from rua_pact import planner as pact

PARENT = "308a1767d7c65451f240e95b17211efa4dad49fac64c1d1332e3fd1bd73b074b"
if sha256(Path(horizon.__file__).read_bytes()).hexdigest() != PARENT:
    raise RuntimeError("Unregistered end-state reader")


def intent(board, words, model):
    names = facts.objects(board)
    return facts.packet(
        model,
        "Read the ENTIRE request including its last clause. Two blocks, one vacant mat. "
        "Classify the requested end result. Swap means BOTH trade places, three transfers, "
        "including when the last instruction returns a temporarily parked block to the other block's old place. "
        "Pair means just TWO transfers, leaving the first block on the spare mat. "
        "Single means move ONE block to the spare and leave the other in place. "
        "Name the originally left or right block that moves first. 'Other' excludes the one kept still. "
        "For a swap without an order, say free. For taps, use each per transfer, once if only at the end, "
        "never when absent or forbidden. Decline impossible or ambiguous instructions.",
        words,
        '"Outcome: " ("swap" | "single" | "pair" | "reject") ". Start: " '
        + facts.enum(["free", *names])
        + ' ". Press: " ("each" | "once" | "never")',
    )


def bind(board, words, proposal, rules, final):
    if (
        pact.veto(words)
        or not proposal.startswith("Outcome: ")
        or not rules.startswith("Keep: ")
    ):
        return None
    shape, raw = proposal[9:].split(". Start: ")
    first, press = raw.split(". Press: ")
    if shape == "reject":
        return None
    n = {"swap": 3, "pair": 2, "single": 1}[shape]
    if n == 1:
        if first == "free" or final is not None:
            return None
    else:
        if final is None or not final.startswith("Spare: "):
            return None
        spare, direction = final[7:].split(". First: ")
        if spare != ("empty" if n == 3 else "occupied") or direction == "unknown":
            return None
        if direction != "free" and first not in ("free", direction):
            return None
        if first == "free":
            first = direction
        if n == 2 and first == "free":
            return None
    choices = {
        label
        for names, (label, path) in horizon.routes(board).items()
        if len(path.moves) == n and first in ("free", names.split()[0])
    }
    if len(choices) != 1:
        return None
    (label,) = choices
    plan = facts.compile_readings(
        board, words, "Goal: " + label + ". Press: " + press, rules, "First: " + first
    )
    if plan is not None and len(plan.moves) != n:
        raise ValueError("Incomplete plan")
    return plan


def decide(rgb, board, words, model, log=None, *, revoked=lambda: False):
    if pact.veto(words):
        return None, {}
    if len(board.state) != 2 or len(board.pads) != 3:
        return pact.decide(rgb, board, words, model, log, revoked=revoked)
    if not horizon.routes(board):
        return None, {}
    replies = {}
    for key, fn in (
        ("intent", intent),
        ("scope", pact.checks),
        ("terminal", horizon.terminal),
    ):
        if revoked():
            return None, replies
        if key == "terminal" and replies["intent"]["text"].startswith(
            ("Outcome: single.", "Outcome: reject.")
        ):
            break
        r = facts.answer(
            fn(board, words, model), model, None if log is None else log[key]
        )
        if any(x["end"] > r["sent"] for x in replies.values()):
            raise ValueError("Out of order")
        replies[key] = r
    return bind(
        board,
        words,
        replies["intent"]["text"],
        replies["scope"]["text"],
        replies.get("terminal", {}).get("text"),
    ), replies
