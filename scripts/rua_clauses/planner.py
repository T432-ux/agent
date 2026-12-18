"""Two independent readings of the same instruction on a measured scene.

One enumerates changes to the observable layout. The other identifies protected
items, required precedence and permission to touch a control, without seeing
any candidate, route or previous model answer. No episode or semantic labels.
"""

from itertools import combinations
from math import dist

from rua_anchor.binding import decode
from rua_button_veto.permission import restriction
from rua_options.actions import expand, options
from rua_turns.priority import query
from rua_turns.review import fingerprint


def name(index):
    return chr(65 + index)


def reference(board):
    xy = board.centres()
    if any(dist(a, b) < 0.025 for a, b in combinations(xy, 2)):
        raise ValueError("Overlapping reference points")
    start = board.state
    order = sorted(range(len(start)), key=lambda i: xy[start[i]][0])
    rank = {}
    if all(xy[start[j]][0] - xy[start[i]][0] > 0.025 for i, j in zip(order, order[1:])):
        rank = (
            {order[0]: " (leftmost)", order[-1]: " (rightmost)"}
            if len(start) > 1
            else {}
        )
    objects = ", ".join(
        name(i) + rank.get(i, "") + " on mat " + str(p + 1) for i, p in enumerate(start)
    )
    vacant = ", ".join(str(i + 1) for i in range(len(xy)) if i not in start)
    return f"Objects: {objects}. Free mats: {vacant}. Buttons: {len(board.switches)}."


def moving_names(board, path):
    touched = {m.item for m in path.moves}
    return "".join(name(i) for i in range(len(board.state)) if i not in touched) or "-"


def effect(board, path):
    initial = board.state
    changed = [i for i, p in enumerate(path.final) if p != initial[i]]
    terms = []
    if len(changed) == 2 and all(
        path.final[i] == initial[j] for i, j in zip(changed, reversed(changed))
    ):
        terms.append("swap " + " and ".join(map(name, changed)))
    else:
        for i in changed:
            p = path.final[i]
            site = (
                (name(initial.index(p)) + "'s original mat")
                if p in initial
                else f"free mat {p + 1}"
            )
            terms.append(name(i) + " goes to " + site)
    still = moving_names(board, path)
    if still != "-":
        terms.append("keep " + still + " still")
    return ", ".join(terms)


def goals(board):
    # An outcome can have several equally short realizations. Never infer a
    # motion permission from an end location that happens to be unchanged.
    items = {}
    for path in options(board):
        items.setdefault((path.final, moving_names(board, path)), []).append(path)
    return {str(i + 1): paths for i, paths in enumerate(items.values())}


def alternatives(words):
    return " | ".join(f'"{v}"' for v in words)


def goal_request(board, words, model):
    cards = goals(board)
    lines = [f"{key}. {effect(board, paths[0])}" for key, paths in cards.items()]
    system = (
        "Select the requested final change and button schedule. Labels refer to original "
        "objects, even after a move. Interpret 'other' relative to the object the user "
        "has just identified. An intermediate placement is not an extra goal. "
        "Use N for no press, F for one press after everything, E for one after each move. "
        "Return X for a conflict, cancellation, missing information, or any unsupported step. "
        "The only operations are transferring objects to empty mats and tapping a button. "
        "Return the option number and schedule."
    )
    user = "\n".join([reference(board), *lines, "User: " + words])
    grammar = 'root ::= "X" | ((' + alternatives(cards) + ') " " [NFE])\n'
    return query(model, system, user, grammar)


def rule_request(board, words, model):
    letters = "".join(name(i) for i in range(len(board.state)))
    kept = ["-"] + [
        "".join(v) for n in range(1, len(letters) + 1) for v in combinations(letters, n)
    ]
    system = (
        "Audit physical permissions in the user's instruction, not a candidate plan. "
        "Independently identify three facts. KEEP is the set of objects that must stay "
        "put (all objects outside the requested moves), in alphabetical order, or - if "
        "all must move. FIRST is the letter the user requires moving first, or * if free. "
        "PRESS is NEVER when no press is requested or it is prohibited throughout, "
        "END when one press is requested only after finishing, EACH for a press after "
        "every placement. A temporary ban before completion can coexist with END. "
        "Each object can move only onto a free mat. Only a push and release is supported. "
        "Use STOP for cancellations, contradictions, ambiguity or unsupported operations."
    )
    grammar = (
        'root ::= "STOP" | ("KEEP " ('
        + alternatives(kept)
        + ') " FIRST " ('
        + alternatives(["*", *letters])
        + ') " PRESS " ("NEVER" | "END" | "EACH"))\n'
    )
    return dict(
        query(model, system, reference(board) + "\nUser: " + words, grammar),
        max_tokens=24,
    )


def resolve(board, words, effect_code, permit):
    if effect_code == "X" or permit == "STOP" or restriction(words) == "decline":
        return None
    key, contact = effect_code.split()
    keep, still, first, priority, press, mode = permit.split()
    if (keep, first, press) != ("KEEP", "FIRST", "PRESS") or contact not in (
        "N",
        "F",
        "E",
    ):
        raise ValueError("Malformed readings")
    if contact != "N" and (
        restriction(words) != "unchanged" or len(board.switches) != 1
    ):
        return None
    choices = options(board)
    if key not in goals(board):
        raise ValueError("Unknown outcome")
    feasible = []
    for candidate in goals(board)[key]:
        if moving_names(board, candidate) != still:
            continue
        if priority not in ("*", name(candidate.moves[0].item)):
            continue
        expected = {"N": "NEVER", "E": "EACH", "F": "END"}[contact]
        if mode != expected and not (
            len(candidate.moves) == 1 and {mode, expected} == {"END", "EACH"}
        ):
            continue
        # Re-check every intermediate state, not just the terminal layout.
        current = board.state
        for move in candidate.moves:
            if name(move.item) in still:
                raise ValueError("Protected object")
            current = move.apply(current)
        if current != candidate.final:
            raise ValueError("Changed plan")
        feasible.append(candidate)
    if not feasible:
        return None
    sites = board.centres()
    path = min(
        feasible,
        key=lambda p: sum(dist(sites[m.source], sites[m.destination]) for m in p.moves),
    )
    button = "-" if contact == "N" else contact + next(iter(board.switches))
    raw = expand(board, f"{choices.index(path) + 1} {button}", inverse=False)
    return decode(board, raw)


def ask(request, model, stored):
    if stored is None:
        from rua_stream.decide import complete

        stored = complete(request, model)
    if (
        stored["request_sha256"] != fingerprint(request)
        or not stored["sent"] <= stored["first"] <= stored["end"]
        or not 0 < stored["output_tokens"] <= request["max_tokens"]
        or stored["input_tokens"] <= 0
    ):
        raise ValueError("Mismatched model response")
    return stored


def decide(rgb, board, words, model, log=None, *, revoked=lambda: False):
    """No further model requests after an input was revoked. Pixels are measured upstream."""
    if not goals(board) or restriction(words) == "decline" or revoked():
        return None, {}
    intent = ask(
        goal_request(board, words, model), model, None if log is None else log["intent"]
    )
    answers = {"intent": intent}
    if revoked():
        return None, answers
    rules = ask(
        rule_request(board, words, model), model, None if log is None else log["rules"]
    )
    if rules["sent"] < intent["end"]:
        raise ValueError("Responses out of order")
    answers["rules"] = rules
    return resolve(board, words, intent["text"], rules["text"]), answers
