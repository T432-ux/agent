"""Intersect an observable goal with independently expressed contact permissions."""

from itertools import combinations
from math import dist

from rua_anchor.binding import decode
from rua_button_veto.permission import restriction
from rua_options.actions import expand, options
from rua_turns.priority import query
from rua_turns.review import fingerprint


def objects(board):
    initial = board.state
    xy = board.centres()
    order = sorted(range(len(initial)), key=lambda i: xy[initial[i]][0])
    if any(
        xy[initial[b]][0] - xy[initial[a]][0] < 0.025 for a, b in zip(order, order[1:])
    ):
        return ()
    names = [f"item {i + 1}" for i in range(len(initial))]
    if len(order) > 1:
        names[order[0]], names[order[-1]] = "left", "right"
    return tuple(names)


def goal(board, path, names):
    initial = board.state

    def label(site):
        if site in initial:
            return names[initial.index(site)] + "'s position"
        return "spare" if len(initial) + 1 == len(board.pads) else f"site {site + 1}"

    moved = sorted({m.item for m in path.moves})
    if len(path.moves) == 1:
        step = path.moves[0]
        return "only " + names[step.item] + " to " + label(step.destination)
    if len(moved) == 2 and all(
        path.final[i] == initial[j] for i, j in zip(moved, reversed(moved))
    ):
        return "exchange " + " and ".join(names[i] for i in moved)
    return "sequence " + ", then ".join(
        names[m.item] + " to " + label(m.destination) for m in path.moves
    )


def cards(board):
    names = objects(board)
    if not names:
        return {}
    choices = {}
    for p in options(board):
        choices.setdefault(goal(board, p, names), []).append(p)
    return choices


def enum(values):
    return "(" + " | ".join('"' + v + '"' for v in values) + ")"


def packet(model, system, user, grammar):
    return dict(query(model, system, user, "root ::= " + grammar + "\n"), max_tokens=48)


def target(board, words, model):
    labels = list(cards(board))
    system = (
        "Translate to a concise robot command. Use the ORIGINAL left and right block names, "
        "not the arm or the mat side. 'Other' means the one NOT just mentioned. "
        "When one stays still, move only the remaining one. Exchange uses the spare "
        "as temporary space. Sequence means explicitly stopping short of a full exchange. "
        "Choose one outcome from this live menu: " + " / ".join(labels) + ". "
        "Also identify whether to press the button never, once at the very end, or after each move. "
        "Reject any unsupported operation or cancelled request. Only transfer and press are available."
    )
    grammar = (
        '"Goal: " '
        + enum(labels + ["reject"])
        + ' ". Press: " ("never" | "once" | "each")'
    )
    return packet(model, system, words, grammar)


def protected(board, words, model):
    names = objects(board)
    values = ["none"] + [
        " and ".join(v)
        for n in range(1, len(names) + 1)
        for v in combinations(names, n)
    ]
    system = (
        "Determine the protected objects and contact rules from an operator request. "
        "The objects are " + ", ".join(names) + ". "
        "Keep means which objects must stay in place throughout. When all participate in transfers, "
        "keep none, even if one goes first. A single-object transfer leaves all others fixed. "
        "The pushbutton can be pressed and released, never rotated or moved. "
        "Button is off if no press is requested, last for one press only at the end, repeat for "
        "one per move. Use invalid for conflicting demands, cancellation or unsupported operations."
    )
    grammar = (
        '"Keep: " '
        + enum(values)
        + ' ". Button: " ("off" | "last" | "repeat" | "invalid")'
    )
    return packet(model, system, words, grammar)


def precedence(board, words, model):
    system = (
        "Which block must go FIRST according to the operator? Return free if the user only states "
        "a final goal or a press schedule. Explicit step sequences impose a first block. "
        "Refer to each object by its original position."
    )
    return packet(
        model, system, words, '"First: " ' + enum(["free", *objects(board), "unknown"])
    )


def compile_readings(board, words, intent, rules, priority):
    if (
        not intent.startswith("Goal: ")
        or not rules.startswith("Keep: ")
        or not priority.startswith("First: ")
    ):
        raise ValueError("Malformed proposal")
    label, press = intent[6:].split(". Press: ")
    locked, mode = rules[6:].split(". Button: ")
    first = priority[7:]
    if label == "reject" or mode == "invalid" or restriction(words) == "decline":
        return None
    if press not in ("never", "once", "each") or mode not in ("off", "last", "repeat"):
        raise ValueError("Unknown contact permission")
    if press != "never" and (
        len(board.switches) != 1 or restriction(words) != "unchanged"
    ):
        return None
    names = objects(board)
    viable = []
    for p in cards(board)[label]:
        touched = {m.item for m in p.moves}
        fixed = (
            " and ".join(name for i, name in enumerate(names) if i not in touched)
            or "none"
        )
        if locked != fixed or first not in ("free", names[p.moves[0].item]):
            continue
        if {"never": "off", "once": "last", "each": "repeat"}[press] != mode and not (
            len(p.moves) == 1 and press != "never" and mode != "off"
        ):
            continue
        viable.append(p)
    if not viable or len({p.final for p in viable}) != 1:
        return None
    xy = board.centres()
    path = min(
        viable,
        key=lambda p: sum(dist(xy[m.source], xy[m.destination]) for m in p.moves),
    )
    key = (
        "-"
        if press == "never"
        else ("F" if press == "once" else "E") + next(iter(board.switches))
    )
    action = f"{options(board).index(path) + 1} {key}"
    plan = decode(board, expand(board, action, inverse=False))
    if plan.moves != path.moves or plan.positions != path.final:
        raise ValueError("Compiler mismatch")
    return plan


def answer(request, model, saved):
    if saved is None:
        from rua_stream.decide import complete

        saved = complete(request, model)
    if (
        saved["request_sha256"] != fingerprint(request)
        or not saved["sent"] <= saved["first"] <= saved["end"]
        or not 0 < saved["output_tokens"] <= request["max_tokens"]
        or saved["input_tokens"] <= 0
    ):
        raise ValueError("Stale or invalid receipt")
    return saved


def decide(rgb, board, words, model, log=None, *, revoked=lambda: False):
    if not cards(board) or restriction(words) == "decline":
        return None, {}
    replies = {}
    for task in (target, protected, precedence):
        if revoked():
            return None, replies
        tag = task.__name__
        if task == precedence:
            label = replies["target"]["text"][6:].split(". Press: ")[0]
            if len(cards(board).get(label, [])) < 2:
                break
        result = answer(
            task(board, words, model), model, None if log is None else log[tag]
        )
        if any(r["end"] > result["sent"] for r in replies.values()):
            raise ValueError("Clock mismatch")
        replies[tag] = result
    return (
        compile_readings(
            board,
            words,
            replies["target"]["text"],
            replies["protected"]["text"],
            replies.get("precedence", {}).get("text", "First: free"),
        ),
        replies,
    )
