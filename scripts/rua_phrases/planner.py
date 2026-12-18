"""Ground words directly in names for visible objects and allowable transfers.

A first reading identifies the requested operation. A second independent reading
extracts scope and contact permissions, without a plan or any answer history.
"""

from itertools import combinations
from math import dist

from rua_anchor.binding import decode
from rua_button_veto.permission import restriction
from rua_options.actions import expand, options
from rua_turns.priority import query
from rua_turns.review import fingerprint


def vocabulary(board):
    xy = board.centres()
    state = board.state
    ids = sorted(range(len(state)), key=lambda i: xy[state[i]][0])
    if any(xy[state[j]][0] - xy[state[i]][0] < 0.025 for i, j in zip(ids, ids[1:])):
        return ()
    names = [f"object {i + 1}" for i in range(len(state))]
    if len(names) > 1:
        names[ids[0]], names[ids[-1]] = "left", "right"
    return tuple(names)


def changed(board, path, labels):
    before = board.state
    changed = [i for i, p in enumerate(path.final) if p != before[i]]
    if len(changed) == 2 and all(
        path.final[i] == before[j] for i, j in zip(changed, reversed(changed))
    ):
        return "swap " + " and ".join(labels[i] for i in changed)
    return ", then ".join(
        labels[m.item]
        + " to "
        + (
            labels[before.index(m.destination)] + "'s place"
            if m.destination in before
            else (
                "empty"
                if len(board.pads) - len(before) == 1
                else "mat " + str(m.destination + 1)
            )
        )
        for m in path.moves
    )


def described(board):
    names = vocabulary(board)
    if not names:
        return {}
    labels = {}
    for p in options(board):
        label = changed(board, p, names)
        labels.setdefault(label, []).append(p)
    return labels


def choices(strings):
    return " | ".join('"' + k + '"' for k in strings)


def packet(system, user, model, grammar):
    return dict(query(model, system, user, grammar), max_tokens=48)


def request(board, words, model):
    goals = described(board)
    system = (
        "Translate the user's physical goal to plain English. The original left and right "
        "objects keep their identities. 'Other' excludes the object just named. "
        "A swap exchanges the two occupied sites and leaves the spare mat free. "
        "Choose the exact requested goal. The suffix describes requested button use: "
        "no press, once at end, or after each move. No request to press means no press. "
        "Available controls only move an object to a free mat or momentarily press a button. "
        "Reject unsupported, ambiguous, contradictory or cancelled orders. "
        "Allowed goals: " + " / ".join(goals) + "."
    )
    grammar = (
        'root ::= "reject" | (('
        + choices(goals)
        + ') " ; " ('
        + choices(["no press", "once at end", "after each move"])
        + "))\n"
    )
    return packet(system, words, model, grammar)


def mover_label(items, labels):
    if len(items) == len(labels):
        return "all"
    return " and ".join(labels[i] for i in sorted(items)) + " only"


def permissions(board, words, model):
    labels = vocabulary(board)
    sets = [
        mover_label(subset, labels)
        for n in range(1, len(labels) + 1)
        for subset in combinations(range(len(labels)), n)
    ]
    system = (
        "You are checking an operator's instruction. Return the set of objects the operator "
        "wants moved, not the ones that must remain still. Include ALL if the instruction "
        "involves moving multiple objects in turn and all objects participate. "
        "Next, identify the first mover if specified, otherwise free. "
        "Finally, decide the button rule. Never press without explicit permission. "
        "No midway presses plus one final confirmation means last. A request to press "
        "after every transfer means each. The button is a push button and cannot rotate. "
        "Return STOP if any part is unsupported or contradictory, or for a cancellation."
    )
    grammar = (
        'root ::= "STOP" | ("Move " ('
        + choices(sets)
        + ') ". First " ('
        + choices(["free", *labels])
        + ') ". Button " ("never" | "last" | "each"))\n'
    )
    return packet(
        system,
        "Objects from left to right: " + ", ".join(labels) + ".\nUser: " + words,
        model,
        grammar,
    )


def resolve(board, words, goal, rule):
    if goal == "reject" or rule == "STOP" or restriction(words) == "decline":
        return None
    instruction, mode = goal.split(" ; ")
    if instruction not in described(board) or not rule.startswith("Move "):
        raise ValueError("Malformed selection")
    allowed, tail = rule[5:].split(". First ")
    first, timing = tail.split(". Button ")
    freq = {"no press": "never", "once at end": "last", "after each move": "each"}[mode]
    if freq != "never" and (
        len(board.switches) != 1 or restriction(words) != "unchanged"
    ):
        return None
    labels = vocabulary(board)
    feasible = []
    for p in described(board)[instruction]:
        if mover_label({m.item for m in p.moves}, labels) != allowed:
            continue
        if first not in ("free", labels[p.moves[0].item]):
            continue
        if freq != timing and not (
            len(p.moves) == 1 and {freq, timing} == {"each", "last"}
        ):
            continue
        feasible.append(p)
    if not feasible or len({p.final for p in feasible}) != 1:
        return None
    xy = board.centres()
    path = min(
        feasible,
        key=lambda p: sum(dist(xy[m.source], xy[m.destination]) for m in p.moves),
    )
    signal = (
        "-"
        if freq == "never"
        else ("F" if freq == "last" else "E") + next(iter(board.switches))
    )
    code = f"{options(board).index(path) + 1} {signal}"
    compiled = decode(board, expand(board, code, inverse=False))
    if compiled.moves != path.moves or compiled.positions != path.final:
        raise ValueError("Compiler disagrees with requested effects")
    return compiled


def call(body, model, response):
    if response is None:
        from rua_stream.decide import complete

        response = complete(body, model)
    if (
        response["request_sha256"] != fingerprint(body)
        or not response["sent"] <= response["first"] <= response["end"]
        or not 0 < response["output_tokens"] <= body["max_tokens"]
        or response["input_tokens"] <= 0
    ):
        raise ValueError("Invalid model receipt")
    return response


def decide(rgb, board, words, model, log=None, *, revoked=lambda: False):
    if not described(board) or restriction(words) == "decline" or revoked():
        return None, {}
    goal = call(
        request(board, words, model), model, None if log is None else log["goal"]
    )
    replies = {"goal": goal}
    if revoked():
        return None, replies
    rules = call(
        permissions(board, words, model), model, None if log is None else log["rules"]
    )
    if rules["sent"] < goal["end"]:
        raise ValueError("Overlapping receipts")
    replies["rules"] = rules
    return resolve(board, words, goal["text"], rules["text"]), replies
