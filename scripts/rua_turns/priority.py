"""Ask whether there is a sequencing requirement before binding a first mover."""

from rua_anchor import menu as general
from rua_anchor.binding import reconcile
from rua_choices import visual
from rua_options.actions import options
from rua_transfer.serve_models import endpoint
from .review import combine, alternatives, fingerprint


def query(model, system, text, grammar):
    return dict(
        model=endpoint(model)[0],
        messages=[dict(role="system", content=system), dict(role="user", content=text)],
        temperature=0,
        seed=42,
        max_tokens=6,
        grammar=grammar,
        stream=True,
        stream_options=dict(include_usage=True),
    )


def directed(words, model):
    return query(
        model,
        "Is the USER telling us which of several objects must be moved FIRST? "
        "Answer Yes only when a particular starting object or a specific sequence of "
        "object transfers is explicitly requested. A goal, a tool, a support surface, "
        "a count or a button schedule alone does not specify the order of the objects. "
        "If the robot may choose which object goes first answer No.",
        words,
        'root ::= "Yes" | "No"\n',
    )


def identify(board, words, model):
    ids = "ABCDE"[: len(board.state)]
    return query(
        model,
        "Identify the FIRST block the user says to move. Return its original letter, "
        "not the destination. If there is no such block, answer STOP.",
        general.reference(board) + "\nUser: " + words,
        f'root ::= "STOP" | [{ids}]\n',
    )


def decision(scope, item):
    assert scope["text"] in ("Yes", "No") and (scope["text"] == "Yes") == (
        item is not None
    )
    checks = [scope, item] if item else [scope]
    return dict(
        scope=scope,
        item=item,
        text=item["text"] if item else "FREE",
        input_tokens=sum(a["input_tokens"] for a in checks),
        output_tokens=sum(a["output_tokens"] for a in checks),
        sent=scope["sent"],
        first=scope["first"],
        end=checks[-1]["end"],
        request_sha256=fingerprint([v["request_sha256"] for v in checks]),
    )


def order(board, words, model):
    from rua_stream.decide import complete

    scope = complete(directed(words, model), model)
    item = (
        complete(identify(board, words, model), model)
        if scope["text"] == "Yes"
        else None
    )
    return decision(scope, item)


def check_order(board, words, model, result):
    scope, item = result["scope"], result["item"]
    requests = [(directed(words, model), scope)]
    if item:
        assert scope["end"] <= item["sent"]
        assert item["text"] in [*"ABCDE"[: len(board.state)], "STOP"]
        requests.append((identify(board, words, model), item))
    for body, r in requests:
        assert "image_sha256" not in r and fingerprint(body) == r["request_sha256"]
        assert 0 < r["output_tokens"] <= body["max_tokens"] and r["input_tokens"] > 0
        assert r["sent"] <= r["first"] <= r["end"]
    assert decision(scope, item) == result


def ask(board, words, model, other):
    if len(alternatives(board, visual.describe(board, other["text"], "reverse"))) > 1:
        return order(board, words, model)
    return None


def review(rgb, board, first, words, model):
    from rua_panel.menu import answer

    if not options(board):
        return general.review(board, first, words, model)
    other = answer(visual.packet(rgb, board, words, model, view="reverse"), model)
    return combine(board, first, other, ask(board, words, model, other))


def verify(board, first, words, model, reply):
    if not options(board):
        return general.check(board, first, words, model, reply)
    other = reply["panel"]
    timing = reply["order"]
    assert 0 < other["output_tokens"] <= 10 and other["input_tokens"] > 0
    assert other["sent"] <= other["first"] <= other["end"]
    if timing:
        assert other["end"] <= timing["sent"]
        check_order(board, words, model, timing)
    assert reply == combine(board, first, other, timing)
    return reconcile(board, first, reply["readback"])[0]


def check(rgb, board, first, words, model, reply):
    if options(board):
        body, pic = visual.packet(rgb, board, words, model, view="reverse")
        assert (
            fingerprint(body) == reply["panel"]["request_sha256"]
            and pic == reply["image_sha256"]
        )
    return verify(board, first, words, model, reply)
