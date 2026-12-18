"""Check the inventory of operations independently of the concrete steps."""

from rua_contract.planner import confirmed_prefix
from rua_facts import planner as facts
from rua_terms import planner as terms


def limits(board, words, model):
    return facts.packet(
        model,
        "Check whether the WHOLE user request consists only of supported operations. "
        "You can transfer blocks between marked positions by lifting and placing, use a spare for "
        "swapping, finish after a partial sequence, avoid certain blocks, and optionally TAP a "
        "button once at the end OR once per placement. Instructions to leave something alone or "
        "not press are allowed. No other actions, devices, repetitions, duration or special manner "
        "of motion are available. Even one extra operation or impossible demand means unsupported. "
        "Classify the COMPLETE requested result, not the first step. One block placed on a vacant "
        "site is single. Two moves ending with the spare occupied are partial. Trading places, "
        "including enumerated steps ending at each other's places, is exchange.",
        words,
        '"Operation: " ("single" | "partial" | "exchange" | "unsupported" | "unclear")',
    )


def purpose(board, candidate):
    if len(candidate.moves) == 1:
        return "single"
    if len(board.state) == 2 and len(board.pads) == 3:
        if (
            candidate.positions == tuple(reversed(board.state))
            and len(candidate.moves) == 3
        ):
            return "exchange"
        if (
            len(candidate.moves) == 2
            and len(set(candidate.positions) - set(board.state)) == 1
        ):
            return "partial"
    return None


def decide(rgb, board, words, model, log=None, *, revoked=lambda: False):
    proposal, answers = terms.decide(rgb, board, words, model, log, revoked=revoked)
    if revoked():
        return None, answers
    if not proposal:
        proposal = confirmed_prefix(board, words, answers)
    if not proposal or revoked():
        return None, answers
    category = purpose(board, proposal)
    if not category:
        return None, answers
    reply = facts.answer(
        limits(board, words, model), model, None if log is None else log["inventory"]
    )
    if any(x["end"] > reply["sent"] for x in answers.values()):
        raise ValueError("Inventory out of order")
    answers["inventory"] = reply
    if revoked() or reply["text"] != "Operation: " + category:
        return None, answers
    return proposal, answers
