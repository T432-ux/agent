"""Disambiguate a requested endpoint from a prefix. All moves need a witness."""

from hashlib import sha256
from pathlib import Path
import re
from unicodedata import normalize

from rua_facts import planner as facts
from rua_horizon import planner as horizon
from rua_pact import planner as pact

PARENT = "308a1767d7c65451f240e95b17211efa4dad49fac64c1d1332e3fd1bd73b074b"
if sha256(Path(horizon.__file__).read_bytes()).hexdigest() != PARENT:
    raise RuntimeError("Wrong terminal check")


def count_request(board, words, model):
    # Do not give the judge a proposed route, numbered menu or previous answers.
    return facts.packet(
        model,
        "Count the individual block placements that the speaker EXPLICITLY describes. "
        "Read through the end. Moving an already parked object to yet another location "
        "is another placement. Waiting, stopping, leaving something still and pressing "
        "a button do not count. Do not add an implied move just to finish an exchange. "
        "If this is not an explicit list of two or three placements, answer unclear.",
        words,
        '"Placements: " ("two" | "three" | "unclear")',
    )


def units(words):
    """A conservative independent veto. A cue is not a command or a role."""
    text = normalize("NFKC", words).casefold()
    conjunction = r"(?:[,;。.!?，、；]+|\b(?:and then|then|next|finally|afterwards)\b)"
    motions = r"\b(?:mov(?:e|ing)|put(?:ting)?|plac(?:e|ing)|transfer(?:ring)?|shift(?:ing)?|set(?:ting)?|carry(?:ing)?|park(?:ing)?|return(?:ing)?)\b"
    zh = r"(?:先|再|接着|接下来|最后|放|摆|挪|移|搬|送|置|归还|填)(?:回|到|去|上|在|进|至|入|往|向|于)"
    parts = [p.strip() for p in re.split(conjunction, text) if p.strip()]
    return sum(bool(re.search(motions + "|" + zh, p)) for p in parts)


def stable(board, words, intent, scope, first):
    # Equivalent shortest routes around one vacancy visit the three edges of
    # the same triangle. Tiny differences in floating-point summation must not
    # turn a free order into a different authorisation at the next observation.
    label = intent[6:].split(". Press: ")[0]
    options = facts.cards(board).get(label, [])
    if (
        len(options) > 1
        and first == "First: free"
        and len(board.pads) == 3
        and len(board.state) == 2
    ):
        if all(
            len(p.moves) == 3 and {m.source for m in p.moves} == set(range(3))
            for p in options
        ):
            names = facts.objects(board)
            first = "First: " + min(names[p.moves[0].item] for p in options)
    return facts.compile_readings(board, words, intent, scope, first)


def decide(rgb, board, words, model, log=None, *, revoked=lambda: False):
    plan, replies = pact.decide(rgb, board, words, model, log, revoked=revoked)
    if revoked() or not replies or "scope" not in replies:
        return None, replies
    if len(board.state) != 2 or len(board.pads) != 3:
        return plan, replies
    intent = replies["goal"]["text"]
    label, press = intent[6:].split(". Press: ")
    scope = replies["scope"]["text"]
    locked, contact = scope[6:].split(". Button: ")
    order = replies.get("order", {}).get("text", "First: free")
    choices = facts.cards(board).get(label, [])
    if not choices or contact == "invalid":
        return None, replies

    def ask(tag, make):
        if revoked():
            return None
        answer = facts.answer(
            make(board, words, model), model, None if log is None else log[tag]
        )
        if any(item["end"] > answer["sent"] for item in replies.values()):
            raise ValueError("Replies out of order")
        replies[tag] = answer
        return answer["text"]

    if locked != "none" and plan is None:
        # Do not authorize additional motion on a disagreement. Permit only
        # an independently restated, single, non-protected move with the same
        # agreed contact frequency.
        alt = ask("retell", facts.target)
        if alt is None or alt.split(". Press: ")[1] != press:
            return None, replies
        candidate = stable(board, words, alt, scope, "First: free")
        if not candidate or len(candidate.moves) != 1:
            return None, replies
        return candidate, replies
    if plan is None:
        return None, replies
    if len(plan.moves) != 2:
        return stable(board, words, intent, scope, order), replies

    count = ask("placements", count_request)
    n = units(words)
    if count == "Placements: two" and n == 2:
        return plan, replies
    if count != "Placements: three" or n != 3:
        return None, replies
    # Only the current graph may extend the prefix. Require explicit
    # evidence for the third transfer and independent final occupancy.
    last = ask("terminal", horizon.terminal)
    name = facts.objects(board)[plan.moves[0].item]
    if last not in ("Spare: empty. First: " + name, "Spare: empty. First: free"):
        return None, replies
    (spare,) = set(range(3)) - set(board.state)
    closing = [
        tag
        for tag, paths in facts.cards(board).items()
        for p in paths
        if len(p.moves) == 3 and p.moves[:2] == plan.moves and spare not in p.final
    ]
    if len(closing) != 1:
        return None, replies
    extended = stable(
        board,
        words,
        "Goal: " + closing[0] + ". Press: " + press,
        scope,
        "First: " + name,
    )
    if not extended or extended.moves[:2] != plan.moves:
        return None, replies
    return extended, replies
