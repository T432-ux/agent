"""Veto partial fulfilment after translating the candidate into explicit, ordinary actions."""

from rua_facts import planner as facts
from rua_terms import planner as terms


def describe(board, plan):
    names = facts.objects(board)

    def site(index):
        if index in board.state:
            return "the original " + names[board.state.index(index)] + " pad"
        return (
            "the initially empty pad"
            if len(board.pads) == len(names) + 1
            else f"pad {index + 1}"
        )

    lines = []
    for i, step in enumerate(plan.moves):
        lines.append(
            f"Move the original {names[step.item]} block to {site(step.destination)}."
        )
        if i in plan.confirmations:
            lines.append("Tap and release the button once.")
    final = ", ".join(
        f"{name} on {site(p)}" for name, p in zip(names, plan.positions, strict=True)
    )
    return " ".join(lines) + " Stop. Final locations: " + final + ". No other actions."


def coverage(board, plan, words, model):
    return facts.packet(
        model,
        "An operator gave a request. An independent audit must decide whether ALL the actions in the "
        "request are covered by the proposed execution. Any missing operation, extra operation, wrong "
        "final state, changed order, protected item, wrong button timing, unsupported action or "
        "contradiction means VETO. Never ignore a separate clause or a different object. "
        "Transferring via a spare space is normal for an exchange. A list ending early must not be "
        "completed as an exchange. The objects keep their original names. Allow any equivalent order "
        "if none was specified. Say YES only if every requirement is met, otherwise VETO.",
        "Operator request:\\n"
        + words
        + "\\nProposed execution:\\n"
        + describe(board, plan),
        '("YES" | "VETO")',
    )


def confirmed_prefix(board, words, answers):
    # For elliptical verbs rely on independent named final occupants and
    # placement count. A separate sentence-level readback is still mandatory.
    if (
        "result" not in answers
        or answers.get("placements", {}).get("text") != "Placements: two"
        or terms.previous.units(words) > 2
    ):
        return None
    proposal = facts.compile_readings(
        board, words, answers["goal"]["text"], answers["scope"]["text"], "First: free"
    )
    if not proposal or len(proposal.moves) != 2:
        return None
    result = terms.states(board).get(answers["result"]["text"][5:])
    if not result or result != answers["goal"]["text"][6:].split(". Press: ")[0]:
        return None
    first = facts.objects(board)[proposal.moves[0].item]
    terminal = answers.get("terminal", {}).get("text", "")
    if not terminal.endswith(". First: " + first):
        return None
    return proposal


def decide(rgb, board, words, model, log=None, *, revoked=lambda: False):
    plan, answers = terms.decide(rgb, board, words, model, log=log, revoked=revoked)
    if revoked():
        return None, answers
    if not plan:
        plan = confirmed_prefix(board, words, answers)
    if not plan or revoked():
        return None, answers
    receipt = facts.answer(
        coverage(board, plan, words, model),
        model,
        None if log is None else log["coverage"],
    )
    if any(x["end"] > receipt["sent"] for x in answers.values()):
        raise ValueError("Coverage arrived before the proposal")
    answers["coverage"] = receipt
    if receipt["text"] != "YES" or revoked():
        return None, answers
    return plan, answers
