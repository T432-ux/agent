"""Select goal placements from a labelled image, then check the proposed scope."""

from hashlib import sha256
from io import BytesIO
import base64

from PIL import Image, ImageDraw, ImageFont

from rua_panel.menu import packet as original, answer


def packet(rgb, words, model):
    body, pic = original(rgb, words, model)
    root = body["messages"][0]["content"]
    root = root.replace(
        "The arms can go home after S, P or K.",
        "G rearrange or exchange square blocks among marked flat pads using vacant pads. "
        "G can also press one confirmation button after EACH move if asked. "
        "The arms can go home after S, P, K or G.",
    )
    body["messages"][0]["content"] = root
    body["grammar"] = "root ::= [HSPKGX]\n"
    return body, pic


def choose(rgb, words, model):
    return answer(packet(rgb, words, model), model)


def picture(rgb, board):
    frame = Image.fromarray(rgb)
    boxes = [p.box for p in board.pads] + [p.box for p in board.switches.values()]
    left = max(0, min(p[0] for p in boxes) - 43)
    right = min(frame.width, max(p[0] + p[2] for p in boxes) + 43)
    top = max(0, min(p[1] for p in boxes) - 46)
    bottom = min(frame.height, max(p[1] + p[3] for p in boxes) + 46)
    scale = min(3.5, 984 / (right - left), 768 / (bottom - top))
    out = frame.crop((left, top, right, bottom)).resize(
        (round((right - left) * scale), round((bottom - top) * scale)),
        Image.Resampling.LANCZOS,
    )
    draw = ImageDraw.Draw(out)
    font = ImageFont.truetype("DejaVuSans-Bold.ttf", 24)

    def label(p, text, colour, above):
        x, y, w, h = p.box
        a = round((x + w / 2 - left) * scale)
        b = round(((y if above else y + h) - top) * scale)
        c = b - 22 if above else b + 22
        draw.line([a, b, a, c], fill="white", width=3)
        draw.rounded_rectangle(
            (a - 17, c - 17, a + 17, c + 17),
            radius=5,
            fill=colour,
            outline="white",
            width=2,
        )
        draw.text((a, c), text, font=font, fill="white", anchor="mm")

    for i, p in enumerate(board.pads):
        label(p, str(i + 1), "#263346", False)
        if i in board.state:
            label(p, chr(65 + board.state.index(i)), "#155940", True)
    for key, p in board.switches.items():
        label(p, key, "#79254e", False)
    return out


def facts(board):
    occupied = ", ".join(
        f"{chr(65 + i)} on pad {p + 1}" for i, p in enumerate(board.state)
    )
    empty = ", ".join(
        str(i + 1) for i in range(len(board.pads)) if i not in board.state
    )
    keys = ", ".join(board.switches) or "none"
    return (
        f"Now: {occupied}. Vacant pads: {empty}. Possible confirmation buttons: {keys}."
    )


def goal_packet(rgb, board, words, model):
    body, _ = packet(rgb, words, model)
    stream = BytesIO()
    picture(rgb, board).save(stream, format="PNG")
    raw = stream.getvalue()
    ids = "".join(chr(65 + i) for i in range(len(board.state)))
    body["messages"][0]["content"] = (
        "Assign a final pad to each block. Digits below circles identify fixed locations. "
        "Green letters above blocks identify objects by their original positions even if they look alike. "
        "Empty locations may be used temporarily by the local planner. Do not output the intermediate moves. "
        "Return one destination digit for each block in this order: " + ids + ". "
        "Then one confirmation letter for the button to press after EACH placement, or - for no button. "
        "Never add a press the user did not request. Use X for missing objects, unsupported operations or uncertainty."
    )
    content = body["messages"][1]["content"]
    content[0]["image_url"]["url"] = "data:image/png;base64," + base64.b64encode(
        raw
    ).decode("ascii")
    content[1]["text"] = facts(board) + "\nRequest: " + words
    sites = "".join(str(i + 1) for i in range(len(board.pads)))
    body.update(
        max_tokens=12,
        grammar='root ::= "X" | '
        + f"[{sites}] " * len(ids)
        + "("
        + " | ".join(f'"{key}"' for key in [*board.switches, "-"])
        + ")\n",
    )
    return body, sha256(raw).hexdigest()


def propose(rgb, board, words, model):
    return answer(goal_packet(rgb, board, words, model), model)


def review_packet(board, goal, words, model):
    from rua_transfer.serve_models import endpoint

    move = ", ".join(
        f"{chr(65 + i)} to pad {p + 1}" for i, p in enumerate(goal.positions)
    )
    signal = (
        "no presses"
        if goal.signal == "-"
        else f"press and release {goal.signal} after EVERY move"
    )
    return dict(
        model=endpoint(model)[0],
        messages=[
            dict(
                role="system",
                content=(
                    "Judge the entire plan against the original user request. The robot may lift each block, "
                    "temporarily store it on a vacant pad, and return both arms home. All destinations refer to final positions. "
                    "Check that none of the required placements are missing. Check the exact confirmation requirement. "
                    "An extra press or a missing press is a mismatch. Answer Y only when every requirement fits, else N."
                ),
            ),
            dict(
                role="user",
                content=f"Request: {words}\n{facts(board)}\nPlan: {move}, {signal}.",
            ),
        ],
        temperature=0,
        seed=42,
        max_tokens=3,
        grammar="root ::= [YN]\n",
        stream=True,
        stream_options=dict(include_usage=True),
    )


def review(board, goal, words, model):
    from rua_stream.decide import complete

    return complete(review_packet(board, goal, words, model), model)
