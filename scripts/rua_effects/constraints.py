"""Ask for the confirmation rule and net physical effect in separate contexts."""

from hashlib import sha256
import json

from rua_anchor.binding import reconcile
from rua_anchor import menu as general
from rua_options.actions import options, sequence
from rua_options.menu import convert
from rua_transfer.serve_models import endpoint


def prompt(model, system, words, grammar, limit):
    return dict(
        model=endpoint(model)[0],
        messages=[
            dict(role="system", content=system),
            dict(role="user", content=words),
        ],
        temperature=0,
        seed=42,
        max_tokens=limit,
        grammar=grammar,
        stream=True,
        stream_options=dict(include_usage=True),
    )


def either(strings):
    return " | ".join(json.dumps(k) for k in strings)


def schedules(board):
    result = {"NO PRESS": "NONE"}
    for k in board.switches:
        result[f"AFTER EACH MOVE {k}"] = f"EACH {k}"
        result[f"ONCE AT END {k}"] = f"FINAL {k}"
    return result


def timing(board, words, model):
    controls = ", ".join(board.switches) or "none"
    system = (
        "Read only the user's requirement about pressing buttons. "
        "NO PRESS means no press requested or presses forbidden. "
        "AFTER EACH MOVE means one press per placement, including temporary moves. "
        "ONCE AT END means a single confirmation when the work is done. "
        "Use STOP for cancellation, impossible or unclear confirmation. "
        "Do not infer presses from the presence of a button. Available buttons: "
        + controls
        + "."
    )
    return prompt(
        model,
        system,
        words,
        "root ::= " + either([*schedules(board), "STOP"]) + "\n",
        12,
    )


def name(initial, final):
    changed = [i for i, (p, q) in enumerate(zip(initial, final, strict=True)) if p != q]
    if len(changed) == 2:
        a, b = changed
        if initial[b] == final[a] and initial[a] == final[b]:
            return f"EXCHANGE {chr(a + 65)} AND {chr(b + 65)}"
    return "MOVE " + " AND ".join(
        f"{chr(65 + i)} TO PAD {final[i] + 1}" for i in changed
    )


def groups(board):
    goals = {}
    for path in options(board):
        goals.setdefault(name(board.state, path.final), []).append(path)
    return goals


def effect(board, words, model):
    outcomes = groups(board)
    branches = []
    for label, paths in outcomes.items():
        choices = ["FREE", *(sequence(p.moves) for p in paths)]
        branches.append(f'("{label}" "\\nOrder: " (' + either(choices) + "))")
    system = (
        "Classify the requested final arrangement, disregarding intermediate storage and "
        "button timing. EXCHANGE means two blocks trade their starting positions. MOVE "
        "lists the blocks that change position and their final pad numbers. Unmentioned "
        "blocks must stay in place. For Order write FREE unless the user prescribes "
        "the steps. If prescribed, write the steps as block and destination, e.g. C4. "
        "If cancelled, unsupported or ambiguous, respond STOP. "
        "Supported final arrangements:\n" + "\n".join(outcomes)
    )
    layout = general.reference(board)
    return prompt(
        model,
        system,
        layout + "\nRequest: " + words,
        'root ::= "STOP" | ' + " | ".join(branches) + "\n",
        48,
    )


def reading(board, rule, instruction):
    if "STOP" in (rule, instruction):
        return "STOP"
    label, order = instruction.split("\nOrder: ")
    paths = groups(board)[label]
    if order != "FREE" and order not in {sequence(p.moves) for p in paths}:
        raise ValueError("Unexpected order for effect")
    at = paths[0].final
    occupants = {p: chr(65 + i) for i, p in enumerate(at)}
    sites = general.anchors(board)
    fields = [f"At {key}={occupants.get(site, '-')}" for key, site in sites.items()]
    return (
        ", ".join(fields) + "\nButton: " + schedules(board)[rule] + "\nOrder: " + order
    )


def digest(value):
    data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    return sha256(data).hexdigest()


def joint(board, plan, rule, goal):
    raw = reading(board, rule["text"], goal["text"])
    _, why = reconcile(board, plan, raw)
    return dict(
        text="N" if why else "Y",
        readback=raw,
        rejected=why,
        request_sha256=digest([rule["request_sha256"], goal["request_sha256"]]),
        input_tokens=rule["input_tokens"] + goal["input_tokens"],
        output_tokens=rule["output_tokens"] + goal["output_tokens"],
        sent=rule["sent"],
        first=rule["first"],
        end=goal["end"],
        timing=rule,
        effect=goal,
    )


def review(board, plan, words, model):
    from rua_stream.decide import complete

    if not options(board):
        return general.review(board, plan, words, model)
    rule = complete(timing(board, words, model), model)
    goal = complete(effect(board, words, model), model)
    return joint(board, plan, rule, goal)


def check(board, plan, words, model, reply):
    if not options(board):
        return general.check(board, plan, words, model, reply)
    first, last = reply["timing"], reply["effect"]
    for body, response in (
        (timing(board, words, model), first),
        (effect(board, words, model), last),
    ):
        assert response["request_sha256"] == digest(body)
        assert (
            0 < response["output_tokens"] <= body["max_tokens"]
            and response["input_tokens"] > 0
        )
        assert response["sent"] <= response["first"] <= response["end"]
        assert "image_sha256" not in response
    assert first["end"] <= last["sent"]
    assert reply == joint(board, plan, first, last)
    return reconcile(board, plan, reply["readback"])[0]


def decision(board, reply):
    assert reply["text"] == convert(board, reply["choice"], inverse=False)
    assert 0 < reply["output_tokens"] <= (10 if options(board) else 80)
