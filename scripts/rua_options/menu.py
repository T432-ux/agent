"""Ground a short choice in observed feasibility, then independently choose an outcome."""

from hashlib import sha256
import json

from rua_anchor import menu as full
from rua_anchor.binding import reconcile
from rua_transfer.serve_models import endpoint
from .actions import description, expand, sequence, slate


def instructions(board, *, inverse):
    if inverse:
        task = (
            "Select the requested END RESULT from the list. When multiple routes are "
            "possible choose unrestricted unless a particular order is required. "
        )
    else:
        task = (
            "Choose one complete plan on this control panel. If several plans "
            "achieve the same result, follow the required order or pick either if free. "
        )
    tags = " ".join(
        f"E{k} = press {k} after EACH move. F{k} = press {k} ONCE at the very end."
        for k in board.switches
    )
    return (
        task + "Use the original block identities. A move such as B3 takes B to pad 3. "
        "Return one option code, a space, then one confirmation code. "
        "Use - if no button is requested. "
        + tags
        + " Answer X for cancellation, uncertainty or any unsupported operation."
    )


def fields(board, words, *, inverse):
    cards = slate(board, inverse=inverse)
    controls = ["-"] + [p + k for p in "EF" for k in board.switches]
    grammar = (
        'root ::= "X" | (card " " key)\ncard ::= '
        + " | ".join(f'"{k}"' for k in cards)
        + "\nkey ::= "
        + " | ".join(f'"{k}"' for k in controls)
        + "\n"
    )
    labels = []
    for code, card in cards.items():
        result = description(board, card.final)
        path = sequence(card.moves)
        if inverse:
            final = ", ".join(
                f"{chr(65 + i)} on {v + 1}" for i, v in enumerate(card.final)
            )
            labels.append(
                f"{code}. {result}. Final: {final}. Order: {path or 'unrestricted'}."
            )
        else:
            labels.append(f"{code}. {path} ({result})")
    blocks = ", ".join(
        f"{chr(65 + i)} on pad {p + 1}" for i, p in enumerate(board.state)
    )
    empty = ", ".join(
        str(i + 1) for i in range(len(board.pads)) if i not in board.state
    )
    keys = ", ".join(board.switches) or "none"
    layout = f"Now: {blocks}. Vacant pads: {empty}. Buttons: {keys}."
    x = [p[0] for p in board.centres()]
    ids = sorted(range(len(board.state)), key=lambda i: x[board.state[i]])
    if len(ids) > 1 and all(
        x[board.state[b]] - x[board.state[a]] > 0.025 for a, b in zip(ids, ids[1:])
    ):
        layout += (
            " Blocks from left to right: " + ", ".join(chr(65 + i) for i in ids) + "."
        )
    content = "\n".join([layout, *labels, "User: " + words])
    return grammar, content


def goal_packet(rgb, board, words, model):
    if not slate(board, inverse=False):
        return full.goal_packet(rgb, board, words, model)
    body, photo = full.goal_packet(rgb, board, words, model)
    grammar, content = fields(board, words, inverse=False)
    body["messages"][0]["content"] = instructions(board, inverse=False)
    body["messages"][1]["content"][1]["text"] = content
    body.update(grammar=grammar, max_tokens=10)
    return body, photo


def request(board, words, model):
    if not slate(board, inverse=True):
        return full.request(board, words, model)
    grammar, content = fields(board, words, inverse=True)
    return dict(
        model=endpoint(model)[0],
        messages=[
            dict(role="system", content=instructions(board, inverse=True)),
            dict(role="user", content=content),
        ],
        temperature=0,
        seed=42,
        max_tokens=10,
        grammar=grammar,
        stream=True,
        stream_options=dict(include_usage=True),
    )


def convert(board, raw, *, inverse):
    return expand(board, raw, inverse=inverse) if slate(board, inverse=inverse) else raw


def propose(rgb, board, words, model):
    from rua_panel.menu import answer

    reply = answer(goal_packet(rgb, board, words, model), model)
    raw = reply["text"]
    return dict(reply, choice=raw, text=convert(board, raw, inverse=False))


def review(board, plan, words, model):
    from rua_stream.decide import complete

    response = complete(request(board, words, model), model)
    raw = response["text"]
    read = convert(board, raw, inverse=True)
    _, why = reconcile(board, plan, read)
    return dict(
        response, choice=raw, readback=read, text="N" if why else "Y", rejected=why
    )


def check(board, plan, words, model, reply):
    body = request(board, words, model)
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    assert sha256(raw).hexdigest() == reply["request_sha256"]
    assert "image_sha256" not in reply and isinstance(reply["choice"], str)
    assert reply["readback"] == convert(board, reply["choice"], inverse=True)
    assert 0 < reply["output_tokens"] <= body["max_tokens"]
    merged, why = reconcile(board, plan, reply["readback"])
    assert reply["rejected"] == why and reply["text"] == ("N" if why else "Y")
    return merged
