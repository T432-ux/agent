"""Ground regions twice in an enlarged working view, without supplying task coordinates."""

from base64 import b64encode
from io import BytesIO
from hashlib import sha256

from PIL import Image, ImageOps

from rua_grounding import boxes
from rua_panel.menu import answer

# Same entire candidate window as the sparse table detector plus a generous
# margin on all sides. No proposed centre or task label chooses the crop.
WINDOW = (20, 72, 620, 372)


def packet(rgb, words, model, mirror):
    body, _ = boxes.packet(rgb, words, model, "S")
    patch = (
        Image.fromarray(rgb).crop(WINDOW).resize((1200, 600), Image.Resampling.LANCZOS)
    )
    if mirror:
        patch = ImageOps.mirror(patch)
    stream = BytesIO()
    patch.save(stream, format="PNG")
    data = stream.getvalue()
    body["messages"][1]["content"][0]["image_url"]["url"] = (
        "data:image/png;base64," + b64encode(data).decode()
    )
    body["messages"][0]["content"] = (
        "Return tight 2D boxes around the small loose stacking blocks in this photo. "
        "Look for a group of similarly sized simple toy cubes of different materials, "
        "each with flat sides. They may have plain colours or wood grain. Ignore much "
        "bigger boxes, other toys, printed patterns and objects attached to other items. "
        "Report separate blocks left to right. Return JSON [[x1,y1,x2,y2],...] with "
        "coordinates normalized from 0 to 1000 relative to this image. No match: []."
    )
    return body, sha256(data).hexdigest()


def propose(rgb, words, model, mirror):
    return answer(packet(rgb, words, model, mirror), model)


def read(text, mirror):
    x0, y0, x1, y1 = WINDOW
    return sorted(
        (
            x0 + (640 - x if mirror else x) * (x1 - x0) / 640,
            y0 + y * (y1 - y0) / 480,
            w * (x1 - x0) / 640,
            h * (y1 - y0) / 480,
        )
        for x, y, w, h in boxes.read(text, "S")
    )
