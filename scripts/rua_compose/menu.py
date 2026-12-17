"""Ground objects visually. Reconstruct the goal by pad without showing a plan."""

from hashlib import sha256
import json

from rua_readback.occupants import request
from rua_transfer.serve_models import endpoint
from .program import compare

SYSTEM = (
    "Read the request using the original labels on the photo. Return the FINAL pad digit "
    "for every green block letter, including unchanged blocks. The blue numbers are fixed "
    "pad locations. Each block keeps its original identity. In an exchange each block ends "
    "on the OTHER block's original pad and the temporary vacant pad ends empty. "
    "Say NONE if no press is requested, EACH and the button letter for confirmation after "
    "every transfer including temporary moves, or FINAL and the button letter for a single "
    "press at the end. For Order use FREE unless the user prescribes the actual steps. "
    "If prescribed, list each move as the block letter followed by its destination digit. "
    "If cancelled, ambiguous, impossible or any operation is unsupported, answer X."
)


def packet(rgb, words, model):
    from rua_layout import menu as layout

    body, photo = layout.packet(rgb, words, model)
    msg = body["messages"][0]
    msg["content"] = msg["content"].replace(
        "G can also press one confirmation button after EACH move if asked.",
        "G supports a specified transfer sequence and optional confirmation after each "
        "move or just once after the entire arrangement.",
    )
    return body, photo


def choose(rgb, words, model):
    from rua_panel.menu import answer

    return answer(packet(rgb, words, model), model)


def goal_packet(rgb, board, words, model):
    from rua_layout import menu as layout

    body, photo = layout.goal_packet(rgb, board, words, model)
    body["messages"][0]["content"] = SYSTEM
    ids = "ABCDE"[: len(board.state)]
    pads = "123456"[: len(board.pads)]
    fields = ' ", " '.join(f'"{k}=" digit' for k in ids)
    keys = "".join(board.switches)
    choice = ' | (("EACH " | "FINAL ") [' + keys + "])" if keys else ""
    body.update(
        max_tokens=80,
        grammar=(
            'root ::= "X" | ('
            + fields
            + ' "\\nButton: " choice "\\nOrder: " ("FREE" | (move'
            + ' (" " move)?' * 7
            + ")))\n"
            + f"digit ::= [{pads}]\n"
            + 'choice ::= "NONE"'
            + choice
            + "\n"
            + f"move ::= [{ids}] digit\n"
        ),
    )
    return body, photo


def propose(rgb, board, words, model):
    from rua_panel.menu import answer

    return answer(goal_packet(rgb, board, words, model), model)


def review(board, plan, words, model):
    from rua_stream.decide import complete

    response = complete(request(board, words, endpoint(model)[0]), model)
    raw = response["text"]
    why = compare(board, plan, raw)
    return dict(response, readback=raw, text="N" if why else "Y", rejected=why)


def check(board, plan, words, model, reply):
    body = request(board, words, endpoint(model)[0])
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    assert sha256(raw).hexdigest() == reply["request_sha256"]
    assert "image_sha256" not in reply and isinstance(reply["readback"], str)
    reason = compare(board, plan, reply["readback"])
    assert reply["rejected"] == reason
    assert reply["text"] == ("N" if reason else "Y")
    return reason
