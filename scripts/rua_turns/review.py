"""Separate suggested paths from user-imposed order constraints."""

from hashlib import sha256
import json

from rua_anchor import menu as general
from rua_anchor.binding import decode, reconcile
from rua_choices import visual
from rua_options.actions import options, sequence
from rua_transfer.serve_models import endpoint


def fingerprint(body):
    return sha256(
        json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def order_packet(board, words, model):
    ids = "ABCDE"[: len(board.state)]
    return dict(
        model=endpoint(model)[0],
        messages=[
            dict(
                role="system",
                content=(
                    "Which original block does the USER explicitly require moving FIRST? "
                    "FREE means the user leaves the block order open. The timing of a button "
                    "press does not specify which block to move first. If one is explicitly "
                    "required to go first, select that block's letter. If cancelled or the "
                    "stated order cannot be understood, respond STOP. Do not choose a preferred route."
                ),
            ),
            dict(role="user", content=general.reference(board) + "\nRequest: " + words),
        ],
        temperature=0,
        seed=42,
        max_tokens=6,
        grammar=f'root ::= "FREE" | "STOP" | [{ids}]\n',
        stream=True,
        stream_options=dict(include_usage=True),
    )


def alternatives(board, text):
    if text == "STOP":
        return ()
    target = decode(board, text, inverse=True).positions
    return tuple(p for p in options(board) if p.final == target)


def combine(board, first, other, order):
    """Only the requested order can constrain two routes with the same effect.

    The second panel independently identifies the goal, number of actions,
    button and timing. Its suggested route is not a claim about the user's
    wording. Bind an explicit first mover only if it selects exactly one path.
    """
    raw = visual.describe(board, other["text"], "reverse")
    choices = alternatives(board, raw)
    assert (len(choices) > 1) == (order is not None)
    readback = raw
    if order is not None:
        key = order["text"]
        matching = [p for p in choices if chr(65 + p.moves[0].item) == key]
        if key == "FREE":
            constraint = "FREE"
        elif len(matching) == 1:
            constraint = sequence(matching[0].moves)
        else:
            constraint = None
        readback = (
            raw.split("Order: ")[0] + "Order: " + constraint if constraint else "STOP"
        )
    _, why = reconcile(board, first, readback)
    replies = [other, order] if order else [other]
    return dict(
        text="N" if why else "Y",
        rejected=why,
        readback=readback,
        panel=other,
        suggestion=raw,
        order=order,
        request_sha256=fingerprint([r["request_sha256"] for r in replies]),
        image_sha256=other["image_sha256"],
        input_tokens=sum(r["input_tokens"] for r in replies),
        output_tokens=sum(r["output_tokens"] for r in replies),
        sent=other["sent"],
        first=other["first"],
        end=replies[-1]["end"],
    )


def ask(board, words, model, other):
    from rua_stream.decide import complete

    reading = visual.describe(board, other["text"], "reverse")
    if len(alternatives(board, reading)) > 1:
        return complete(order_packet(board, words, model), model)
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
    order = reply["order"]
    assert 0 < other["output_tokens"] <= 10 and other["input_tokens"] > 0
    assert other["sent"] <= other["first"] <= other["end"]
    if order:
        assert "image_sha256" not in order
        assert fingerprint(order_packet(board, words, model)) == order["request_sha256"]
        assert 0 < order["output_tokens"] <= 6 and order["input_tokens"] > 0
        assert other["end"] <= order["sent"] <= order["first"] <= order["end"]
    assert reply == combine(board, first, other, order)
    return reconcile(board, first, reply["readback"])[0]


def check(rgb, board, first, words, model, reply):
    if options(board):
        body, pic = visual.packet(rgb, board, words, model, view="reverse")
        assert (
            fingerprint(body) == reply["panel"]["request_sha256"]
            and pic == reply["image_sha256"]
        )
    return verify(board, first, words, model, reply)
