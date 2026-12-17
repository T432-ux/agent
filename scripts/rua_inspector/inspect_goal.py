"""Independent visual review of the user's end state, with no action history text."""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO

STYLES = ("still", "motion", "views", "start")
TASK = (
    "Check the user's requested END STATE in the supplied robot camera evidence. "
    "The robot may have stopped, failed, or moved a different item. "
    "Check all requested objects, relations and destinations. "
    "Touching an object or being near the target alone is insufficient. "
    "Y = the whole requested result is supported. "
    "N = the visible result contradicts at least one requirement. "
    "X = insufficient visual evidence. Respond with one letter only."
)
ONE = "One front image of the state to judge."
LAYOUT = dict(
    still=(ONE, ("last",)),
    start=(ONE, ("first",)),
    motion=(
        "Four front images in reading order, from before motion to the final state at bottom right.",
        ("first", "early", "late", "last"),
    ),
    views=(
        "Two cameras. Front on the left, oblique on the right. Top row before motion, bottom row final.",
        ("first", "start_side", "last", "end_side"),
    ),
)


def packet(language, images, style, alias):
    from PIL import Image

    if style not in STYLES or not language.strip():
        raise ValueError("Unknown view or missing request")
    layout, keys = LAYOUT[style]
    if any(k not in images for k in keys):
        if style == "views" and set(keys) - images.keys() == {"start_side", "end_side"}:
            return None
        raise ValueError("Incomplete view")
    if len(keys) == 1:
        data = images[keys[0]]
    else:
        board = Image.new("RGB", (896, 896))
        for i, k in enumerate(keys):
            with Image.open(BytesIO(images[k])) as im:
                if im.mode != "RGB" or im.size != (448, 448):
                    raise ValueError("Bad RGB observation")
                board.paste(im, (448 * (i % 2), 448 * (i // 2)))
        buf = BytesIO()
        board.save(buf, format="PNG", compress_level=3)
        data = buf.getvalue()
    uri = "data:image/png;base64," + b64encode(data).decode("ascii")
    return dict(
        model=alias,
        temperature=0,
        seed=42,
        max_tokens=4,
        grammar="root ::= [YNX]\n",
        stream=True,
        stream_options={"include_usage": True},
        messages=[
            dict(role="system", content=TASK),
            dict(
                role="user",
                content=[
                    dict(type="image_url", image_url=dict(url=uri)),
                    dict(type="text", text=layout + "\nUser request: " + language),
                ],
            ),
        ],
    ), sha256(data).hexdigest()
