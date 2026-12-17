"""Independent visual review using a different indexing of the measured actions."""

from hashlib import sha256
import json

from rua_anchor.binding import reconcile
from rua_options import menu
from rua_options.actions import options, slate


def reordered(board, raw):
    """Map an independently numbered plan back into the unmodified action alphabet."""
    if raw == "X":
        return "STOP"
    which, key = raw.split(" ")
    n = len(slate(board, inverse=False))
    if not which.isdecimal() or not 1 <= int(which) <= n:
        raise ValueError("Invalid alternate plan code")
    return menu.convert(board, f"{n + 1 - int(which)} {key}", inverse=False)


def packet(rgb, board, words, model, *, view):
    if not options(board):
        raise ValueError("The panel does not fit")
    body, photo = menu.goal_packet(rgb, board, words, model)
    if view == "outcome":
        grammar, content = menu.fields(board, words, inverse=True)
        body["messages"][0]["content"] = menu.instructions(board, inverse=True)
        body["messages"][1]["content"][1]["text"] = content
        body.update(grammar=grammar)
    elif view == "reverse":
        item = body["messages"][1]["content"][1]
        header, *lines = item["text"].split("\n")
        n = len(slate(board, inverse=False))
        cards = [
            f"{j}. " + line.split(". ", 1)[1]
            for j, line in enumerate(reversed(lines[:n]), 1)
        ]
        item["text"] = "\n".join([header, *cards, *lines[n:]])
    else:
        raise ValueError("Unsupported visual review")
    return body, photo


def describe(board, raw, view):
    if view == "outcome":
        return menu.convert(board, raw, inverse=True)
    if view != "reverse":
        raise ValueError("Unknown review")
    if raw == "X":
        return "STOP"
    from rua_anchor.binding import decode
    from rua_options.actions import sequence

    plan = decode(board, reordered(board, raw))
    match = next(
        key
        for key, card in slate(board, inverse=True).items()
        if card.final == plan.positions and sequence(card.moves) == sequence(plan.moves)
    )
    return menu.convert(board, match + " " + raw.split(" ")[1], inverse=True)


def review(rgb, board, plan, words, model, *, view):
    from rua_panel.menu import answer

    response = answer(packet(rgb, board, words, model, view=view), model)
    raw = response["text"]
    read = describe(board, raw, view)
    _, why = reconcile(board, plan, read)
    return dict(
        response, choice=raw, readback=read, text="N" if why else "Y", rejected=why
    )


def check(rgb, board, plan, words, model, reply, *, view):
    body, photo = packet(rgb, board, words, model, view=view)
    data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    assert reply["request_sha256"] == sha256(data).hexdigest()
    assert (
        photo == reply["image_sha256"]
        and 0 < reply["output_tokens"] <= body["max_tokens"]
    )
    return validate(board, plan, reply, view=view)


def validate(board, plan, reply, *, view):
    assert reply["readback"] == describe(board, reply["choice"], view)
    merged, why = reconcile(board, plan, reply["readback"])
    assert reply["rejected"] == why and reply["text"] == ("N" if why else "Y")
    return merged
