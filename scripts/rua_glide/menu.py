"""A language decision before either robot may move. No episode metadata."""

import base64
from hashlib import sha256
import io

from PIL import Image

SYSTEM = (
    "Select one robot operation from the instruction and the live camera. "
    "P = slide one solid part across the table to cover a flat target of matching outline, "
    "without lifting, then return the arms. The robot can move its hands aside to see better. "
    "G = pick up and hold one object or stack objects, using the grasp menu. "
    "X = stop, uncertain, unsupported, multiple goals or any other request. "
    "P cannot manipulate a tool or several pieces. Reply with one letter only."
)


def packet(rgb, words, model):
    from rua_transfer.serve_models import endpoint

    stream = io.BytesIO()
    Image.fromarray(rgb).save(stream, format="PNG")
    image = stream.getvalue()
    photo = dict(
        type="image_url",
        image_url=dict(
            url="data:image/png;base64," + base64.b64encode(image).decode("ascii")
        ),
    )
    ask = dict(
        model=endpoint(model)[0],
        messages=[
            dict(role="system", content=SYSTEM),
            dict(role="user", content=[photo, dict(type="text", text=words)]),
        ],
        temperature=0,
        seed=42,
        max_tokens=4,
        grammar="root ::= [PGX]\n",
        stream=True,
        stream_options=dict(include_usage=True),
    )
    return ask, sha256(image).hexdigest()


def choose(rgb, words, model):
    from rua_stream.decide import complete

    params, image = packet(rgb, words, model)
    return dict(image_sha256=image, **complete(params, model))
