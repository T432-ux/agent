"""Check the scope of every clause rather than judging the full route twice."""

import re
from unicodedata import normalize

from rua_contract.planner import confirmed_prefix
from rua_facts import planner as facts
from rua_terms import planner as terms


def parts(words):
    utterance = normalize("NFKC", words)
    split = r"(?:[,.!?;。、！？]+|\b(?:and then|then|and|while|but|afterwards)\b|然后|接着|同时|并且|而且)"
    return [
        segment.strip()
        for segment in re.split(split, utterance, flags=re.I)
        if segment.strip()
    ]


def inspect(words, model):
    frags = parts(words)
    if not 1 <= len(frags) <= 16:
        raise ValueError("Unbounded utterance")
    body = "\n".join(f"{i + 1}. {s}" for i, s in enumerate(frags))
    grammar = '"Audit: " ' + ' " " '.join('("OK" | "BAD")' for _ in frags)
    return facts.packet(
        model,
        "Check every numbered phrase for extra demands. Use ONLY this robot's limited abilities: "
        "pick up and relocate cubes between mats, exchange using the spare, or tap a button once "
        "at the end or once per transfer. A move always lifts a block. Restrictions, order, an "
        "explicit stopping point and requests for no button are OK. Mark a phrase BAD if it "
        "requires ANY other operation, tool or object, demands a different tap count, forbids "
        "necessary lifting, or needs a special way of holding or moving. Evaluate only feasibility "
        "of the actions mentioned. A fragment giving context, timing, a location or part of an "
        "allowed action is OK. Do not skip later commands. Give one OK or BAD for each phrase in order.",
        "Entire request: " + words + "\nPhrases to check:\n" + body,
        grammar,
    )


def decide(rgb, board, words, model, log=None, *, revoked=lambda: False):
    proposal, answers = terms.decide(rgb, board, words, model, log, revoked=revoked)
    if revoked():
        return None, answers
    if not proposal:
        proposal = confirmed_prefix(board, words, answers)
    fragments = parts(words)
    if not proposal or revoked() or not 1 <= len(fragments) <= 16:
        return None, answers
    receipt = facts.answer(
        inspect(words, model), model, None if log is None else log["audit"]
    )
    if any(x["end"] > receipt["sent"] for x in answers.values()):
        raise ValueError("Overlapping permission readout")
    answers["audit"] = receipt
    if revoked() or receipt["text"] != "Audit: " + " ".join(["OK"] * len(fragments)):
        return None, answers
    return proposal, answers
