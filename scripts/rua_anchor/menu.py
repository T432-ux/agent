"""Use visible starting sites as stable names for destinations and for readback."""

from hashlib import sha256
import json

from rua_transfer.serve_models import endpoint
from rua_compose import menu as previous
from .binding import anchors, reconcile

RULES = (
    "Each letter names both an original block and its permanent starting site. A digit "
    "names a site that started vacant. These site names do not change during the operation. "
    "For an exchange the blocks take each other's original places. Temporary storage is not "
    "a final destination. Include all blocks. An untouched block stays at its own site. "
    "Moving a single block onto an empty pad and leaving the other blocks in place is valid. "
    "Only press if requested: NONE for no press, EACH plus the control letter after every "
    "transfer, FINAL plus the letter for one press at the very end. Use Order: FREE unless "
    "the user specifies the actual sequence. Then list the steps as block letter followed "
    "by the numbered destination pad, including temporary placements. "
    "For unsupported, cancelled or unclear requests answer STOP."
)


def packet(rgb, words, model):
    body, photo = previous.packet(rgb, words, model)
    msg = body["messages"][0]
    msg["content"] = msg["content"].replace(
        "G rearrange or exchange square blocks among marked flat pads using vacant pads. "
        "G supports a specified transfer sequence and optional confirmation after each "
        "move or just once after the entire arrangement.",
        "G moves ONE OR MORE square blocks between flat mats, leaving other blocks alone. "
        "It can place a block on an empty mat, rearrange or swap via a spare mat, "
        "in automatic or requested order. G itself can also press and release a button "
        "once at the end or after each placement. These combinations only require G.",
    )
    return body, photo


def choose(rgb, words, model):
    from rua_panel.menu import answer

    return answer(packet(rgb, words, model), model)


def reference(board):
    sites = anchors(board)
    layout = ", ".join(
        f"{k} = pad {i + 1} (initially {'empty' if k.isdigit() else 'block ' + k})"
        for k, i in sites.items()
    )
    controls = ", ".join(board.switches) or "none"
    x = [p[0] for p in board.centres()]
    order = sorted(sites, key=lambda key: x[sites[key]])
    if all(x[sites[b]] - x[sites[a]] > 0.025 for a, b in zip(order, order[1:])):
        layout += ". Sites from left to right: " + ", ".join(order)
    return f"Sites: {layout}. Buttons: {controls}."


def grammar(board, *, inverse):
    ids = "ABCDE"[: len(board.state)]
    sites = "".join(anchors(board))
    digits = "123456"[: len(sites)]
    keys = "".join(board.switches)
    choice = ' | (("EACH " | "FINAL ") [' + keys + "])" if keys else ""
    if inverse:
        fields = ' ", " '.join(f'"At {k}=" occupant' for k in sites)
        symbol = f'occupant ::= [{ids}] | "-"\n'
    else:
        fields = ' ", " '.join(f'"{k}->" site' for k in ids)
        symbol = f"site ::= [{sites}]\n"
    return (
        'root ::= "STOP" | ('
        + fields
        + ' "\\nButton: " choice "\\nOrder: " ("FREE" | (move'
        + ' (" " move)?' * 7
        + ")))\n"
        + symbol
        + 'choice ::= "NONE"'
        + choice
        + "\n"
        + f"move ::= [{ids}] [{digits}]\n"
    )


def goal_packet(rgb, board, words, model):
    body, photo = previous.goal_packet(rgb, board, words, model)
    body["messages"][0]["content"] = (
        "Choose the FINAL destination SITE for each block in the photo. "
        "Output block->site. Use the destination's original owner if it had one. "
        + RULES
    )
    body["messages"][1]["content"][1]["text"] = reference(board) + "\nRequest: " + words
    body["grammar"] = grammar(board, inverse=False)
    return body, photo


def propose(rgb, board, words, model):
    from rua_panel.menu import answer

    return answer(goal_packet(rgb, board, words, model), model)


def request(board, words, model):
    system = (
        "What will occupy each starting site when the request is finished? "
        "For each site answer with the letter of the final occupant, or '-' if empty. "
        + RULES
    )
    return dict(
        model=endpoint(model)[0],
        messages=[
            dict(role="system", content=system),
            dict(role="user", content=reference(board) + "\nUser: " + words),
        ],
        temperature=0,
        seed=42,
        max_tokens=80,
        grammar=grammar(board, inverse=True),
        stream=True,
        stream_options=dict(include_usage=True),
    )


def review(board, plan, words, model):
    from rua_stream.decide import complete

    response = complete(request(board, words, model), model)
    raw = response["text"]
    _, why = reconcile(board, plan, raw)
    return dict(response, readback=raw, text="N" if why else "Y", rejected=why)


def check(board, plan, words, model, reply):
    body = request(board, words, model)
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    assert sha256(raw).hexdigest() == reply["request_sha256"]
    assert "image_sha256" not in reply and isinstance(reply["readback"], str)
    merged, why = reconcile(board, plan, reply["readback"])
    assert reply["rejected"] == why
    assert reply["text"] == ("N" if why else "Y")
    return merged
