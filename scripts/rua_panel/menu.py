"""Select a complete capability from the current public view. No episode metadata."""

from hashlib import sha256
from io import BytesIO
import base64

from PIL import Image

from rua_tap.menu import packet as controls


SYSTEM = (
    "Choose ONE menu covering the entire user's physical request from the live overview. "
    "Each menu has its own close-up view and checks. "
    "H lift ONE loose object and keep holding it. "
    "S stack 2 to 4 separate objects on one another, ordered or unordered. "
    "P slide ONE solid object onto a flat mark of matching outline, rotating as needed without lifting. "
    "K press and release one or more buttons directly, including counted repetitions and confirmations. "
    "The arms can go home after S, P or K. H ends holding the object. "
    "A tool can only perform its listed actions. If there is any other operation, a moving target, "
    "or the task requires combining menus, select X to stop. Never choose a tool just for a subgoal. "
    "Use X when uncertain. Answer with one menu letter."
)


def packet(rgb, words, model):
    from rua_transfer.serve_models import endpoint

    if rgb.shape != (480, 640, 3):
        raise ValueError("Bad frame")
    stream = BytesIO()
    Image.fromarray(rgb).resize((448, 336), Image.Resampling.LANCZOS).save(
        stream, format="PNG"
    )
    image = stream.getvalue()
    media = dict(
        type="image_url",
        image_url=dict(
            url="data:image/png;base64," + base64.b64encode(image).decode("ascii")
        ),
    )
    body = dict(
        model=endpoint(model)[0],
        messages=[
            dict(role="system", content=SYSTEM),
            dict(role="user", content=[media, dict(type="text", text=words)]),
        ],
        temperature=0,
        seed=42,
        max_tokens=4,
        grammar="root ::= [HSPKX]\n",
        stream=True,
        stream_options=dict(include_usage=True),
    )
    return body, sha256(image).hexdigest()


def key_packet(rgb, items, words, model):
    params, picture = controls(rgb, items, words, model)
    params["messages"][0]["content"] = params["messages"][0]["content"].replace(
        "Choose M to use the other tools for holding, stacking or sliding objects instead. ",
        "",
    )
    params["grammar"] = params["grammar"].replace('root ::= "M" | "X"', 'root ::= "X"')
    if '"M"' in params["grammar"] or "Choose M" in params["messages"][0]["content"]:
        raise ValueError("The button menu cannot transfer to another operation")
    return params, picture


def answer(planned, model):
    from rua_stream.decide import complete

    body, picture = planned
    return dict(image_sha256=picture, **complete(body, model))


def choose(rgb, words, model):
    return answer(packet(rgb, words, model), model)


def press(rgb, items, words, model):
    return answer(key_packet(rgb, items, words, model), model)
