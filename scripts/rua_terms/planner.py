"""Cross-check an ambiguous prefix against an independent final state description."""

from rua_facts import planner as facts
from rua_horizon import planner as horizon
from rua_spancheck import planner as previous


def states(board):
    names = facts.objects(board)

    def describe(path):
        def where(p):
            if p not in board.state:
                return "spare"
            return names[board.state.index(p)] + " start"

        return ", ".join(
            n + " on " + where(p) for n, p in zip(names, path.final, strict=True)
        )

    return {describe(paths[0]): label for label, paths in facts.cards(board).items()}


def ending(board, words, model):
    options = list(states(board))
    return facts.packet(
        model,
        "Name the final locations after the complete instruction. The route is separate. "
        "Use original object names and original pad names throughout. A completed exchange "
        "leaves each item on the other item's original pad. In a partial arrangement one "
        "item remains on the spare pad. When ordered to stop after a specific step, never "
        "go further. Reply unknown for contradictions, cancellation, unsupported actions "
        "or a missing destination. The available results are: "
        + " / ".join(options)
        + ".",
        words,
        '"End: " ' + facts.enum([*options, "unknown"]),
    )


def decide(rgb, board, words, model, log=None, *, revoked=lambda: False):
    plan, answers = previous.decide(rgb, board, words, model, log, revoked=revoked)
    if plan or revoked() or "placements" not in answers:
        return plan, answers
    intent = answers["goal"]["text"]
    permissions = answers["scope"]["text"]
    prefix = facts.compile_readings(board, words, intent, permissions, "First: free")
    if (
        not prefix
        or len(prefix.moves) != 2
        or len(board.state) != 2
        or len(board.pads) != 3
    ):
        return None, answers

    # Stop on a disagreement among independent views of the terminal goal.
    # No part of the proposed prefix is quoted to either reader.
    def ask(key, make):
        if key not in answers:
            if revoked():
                return None
            response = facts.answer(
                make(board, words, model), model, None if log is None else log[key]
            )
            if any(x["end"] > response["sent"] for x in answers.values()):
                raise ValueError("Overlapping semantic checks")
            answers[key] = response
        return answers[key]["text"]

    result = ask("result", ending)
    if not result or result[5:] not in states(board):
        return None, answers
    label = states(board)[result[5:]]
    spare = ask("terminal", horizon.terminal)
    first = facts.objects(board)[prefix.moves[0].item]
    if not spare or spare.split(". First: ")[1] != first:
        return None, answers
    press = intent.split(". Press: ")[1]
    candidate = previous.stable(
        board,
        words,
        "Goal: " + label + ". Press: " + press,
        permissions,
        "First: " + first,
    )
    if not candidate or candidate.moves[:2] != prefix.moves:
        return None, answers
    (free,) = set(range(3)) - set(board.state)
    empty = free not in candidate.positions
    if spare.split(". ")[0] != ("Spare: empty" if empty else "Spare: occupied"):
        return None, answers
    # Never truncate an explicitly longer list in order to accept a prefix.
    if not empty and (
        previous.units(words) > 2
        or answers["placements"]["text"] == "Placements: three"
    ):
        return None, answers
    return candidate, answers
