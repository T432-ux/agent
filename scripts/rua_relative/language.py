"""Ground a sequence of ordinary object-relative moves in a public RGB-D frame."""

from hashlib import sha256
from base64 import b64encode
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont

SYSTEM = (
    "You operate a table gripper from an overhead picture. Each black letter is an object ID. "
    "IDs stay bound to those physical objects, even after moves. Return the complete sequence, "
    "one five-character code per placement, concatenated. Each code is: piece to pick, reference piece, "
    "direction, two digits for the centre-to-centre distance in cm. Use U for up in the picture, "
    "D for down, L for left, R for right. For a relative shift from the piece's own position, "
    "repeat its ID in the first two slots. For a position relative to a different piece use that "
    "piece's ID in slot two. 'The one just moved' is the subject of the previous placement. "
    "The robot checks the current physical reference when executing. Append every requested step in order. "
    "For example, shift F left 10 cm then put H 19 cm below F gives FFL10HFD19. "
    "If revised, output the complete updated sequence keeping the executed prefix. "
    "If told to pause, stop, cancel, or if the task cannot be expressed exactly, output just X."
)


def view(shot, style="panel"):
    labelled = shot.labelled()
    if style == "frame":
        return labelled
    if style != "panel":
        raise ValueError("Unknown image format")
    pieces = [(k, p) for k, p in shot.regions.items() if p.kind == "piece"]
    if not 1 <= len(pieces) <= 8:
        raise ValueError("Need at least one measured object")
    with Image.open(BytesIO(labelled)) as frame:
        w, h = frame.size
        rows = (len(pieces) + 3) // 4
        panel = Image.new("RGB", (w, h + 108 * rows), "#1c2936")
        panel.paste(frame, (0, 0))
    draw = ImageDraw.Draw(panel)
    raw = Image.fromarray(shot.rgb)
    for i, (name, p) in enumerate(pieces):
        left, top, width, height = p.box
        x = (i % 4) * 120
        y = h + (i // 4) * 108
        tile = raw.crop((left - 2, top - 2, left + width + 2, top + height + 2))
        tile.thumbnail((72, 72))
        scale = 72 / max(tile.size)
        tile = tile.resize(
            tuple(round(q * scale) for q in tile.size), Image.Resampling.NEAREST
        )
        panel.paste(tile, (x + 60 - tile.width // 2, y + 39 - tile.height // 2))
        draw.text(
            (x + 60, y + 92),
            name,
            fill="white",
            font=ImageFont.load_default(size=21),
            anchor="mm",
        )
    buf = BytesIO()
    panel.save(buf, format="PNG", compress_level=2)
    return buf.getvalue()


def packet(shot, word, alias, *, style="panel", update="", previous="", done=0):
    labels = "".join(k for k, v in shot.regions.items() if v.kind == "piece")
    if not labels or not all(k in "ABCDEFGH" for k in labels):
        raise ValueError("Unsupported object labels")
    rgb = view(shot, style)
    digits = f"[{labels}]"
    grammar = (
        'root ::= "X" | move move? move? move?\nmove ::= '
        + f'{digits} {digits} [LRUD] ("0" [89] | [12] [0-9] | "30")\n'
    )
    request = "Black letters above each solid identify the objects."
    if style == "panel":
        request += " Bottom tiles repeat each object at larger scale."
    request += "\nRequest: " + word
    if update:
        request += (
            f"\nYour plan: {previous}\nAlready placed: {done}. The gripper is now holding the next object. "
            "The picture shows the original IDs.\nLatest instruction: " + update
        )
    url = "data:image/png;base64," + b64encode(rgb).decode("ascii")
    return dict(
        model=alias,
        messages=[
            dict(role="system", content=SYSTEM),
            dict(
                role="user",
                content=[
                    dict(type="image_url", image_url=dict(url=url)),
                    dict(type="text", text=request),
                ],
            ),
        ],
        temperature=0,
        seed=42,
        grammar=grammar,
        max_tokens=32,
        stream=True,
        stream_options=dict(include_usage=True),
    ), sha256(rgb).hexdigest()
