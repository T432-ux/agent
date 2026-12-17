"""Choose a measured capability from language and RGB. No access to task metadata."""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO
from PIL import Image
from serve_models import endpoint

GUIDE = (
    "You see the current work area. Choose one available tool that can perform the entire request. "
    "B: grasp one or two freestanding items by their bodies and put them into a common open bin. "
    "R: pinch a lip and transfer one open round vessel onto a round receiving surface. "
    "A: contact program, up to three operations: slide a handle open or closed, turn a control, push, "
    "remove a cover, pick up and set down on a support, to the left or right, or inside a drawer. "
    "Use B or R for a direct transfer of that kind; use A when another operation is required. "
    "X: stop for a cancellation, unsupported request or ambiguity. Give only a single tool letter."
)


def packet(frame, words, profile, rejected=None):
    if not isinstance(words, str) or not words.strip():
        raise ValueError("Missing instruction")
    choices = "BRA"
    question = "Request: " + words
    if rejected:
        if rejected["tool"] not in tuple(choices) or not rejected["reason"]:
            raise ValueError("Invalid prior refusal")
        choices = choices.replace(rejected["tool"], "")
        question += (
            "\nI have not moved the arm. A local measurement blocked tool "
            + rejected["tool"]
            + ": "
            + rejected["reason"]
            + "\nRe-evaluate the whole request on the new image. Select a different suitable tool, or X."
        )
    question += "\nAvailable: " + ", ".join(choices + "X")
    buf = BytesIO()
    Image.fromarray(frame.rgb).save(buf, format="PNG")
    data = buf.getvalue()
    uri = "data:image/png;base64," + b64encode(data).decode("ascii")
    body = dict(
        model=endpoint(profile)[0],
        messages=[
            dict(role="system", content=GUIDE),
            dict(
                role="user",
                content=[
                    dict(type="image_url", image_url=dict(url=uri)),
                    dict(type="text", text=question),
                ],
            ),
        ],
        grammar="root ::= [" + choices + "X]\n",
        max_tokens=4,
        temperature=0,
        seed=42,
        stream=True,
        stream_options={"include_usage": True},
    )
    return body, sha256(data).hexdigest()


def permitted(code, rejected):
    return (
        isinstance(code, str)
        and code in ("B", "R", "A", "X")
        and (not rejected or rejected["tool"] != code)
    )
