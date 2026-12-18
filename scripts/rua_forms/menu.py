"""Offer a disambiguating close-up, or a second interpretation of an unordered set."""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from rua_panel.menu import answer
from rua_survey.selection import packet as regions
from rua_surface.menu import packet as surfaces


def detail_packet(rgb, parts, text, model):
    body, _ = regions(rgb, parts, text, model)
    # Masks restrict the visible candidate in each tile. The full camera
    # exposure stays above the strip to show the context and any occlusion.
    source = Image.fromarray(rgb)
    canvas = Image.new("RGB", (640, 690), "#e0e3e6")
    canvas.paste(source)
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype("DejaVuSans-Bold.ttf", 25)
    for i, (key, part) in enumerate(parts.items()):
        x, y, w, h = part.box
        cx, cy = x + w // 2, y + h // 2
        r = round(0.65 * max(w, h))
        image = Image.fromarray(np.where(part.mask[..., None] > 0, rgb, np.uint8(196)))
        tile = image.crop((cx - r, cy - r, cx + r, cy + r)).resize(
            (194, 194), Image.Resampling.LANCZOS
        )
        left = int((i + 0.5) * 640 / len(parts)) - 97
        canvas.paste(tile, (left, 488))
        draw.rectangle((left, 488, left + 31, 520), fill="black")
        draw.text((left + 16, 504), key, font=font, anchor="mm", fill="white")
    buf = BytesIO()
    canvas.save(buf, format="PNG")
    data = buf.getvalue()
    body["messages"][0]["content"] = (
        "The top picture is the whole table. Touching outlines may have grouped different objects. "
        "The isolated surface patches below have letter tags. Select the patch belonging to the object "
        "the operator wants to lift. The patch may exclude a cap, handle or another material. "
        "Reply X unless exactly one is consistent with the requested description."
    )
    body["messages"][1]["content"][0]["image_url"]["url"] = (
        "data:image/png;base64," + b64encode(data).decode()
    )
    return body, sha256(data).hexdigest()


def detail(rgb, parts, text, model):
    return answer(detail_packet(rgb, parts, text, model), model)


def set_packet(rgb, items, text, model):
    body, pic = surfaces(rgb, items, text, model)
    body["messages"][0]["content"] = (
        "The photo and the tagged close-ups are of the same objects. "
        "Is the user asking to stack ALL and ONLY the tagged solid items, with no required order? "
        "Answer YES if the identities, number of distinct objects and operation match the instruction. "
        "NO if any item is missing, excluded or inappropriate, if there is an order, an extra operation, "
        "a designated destination or any ambiguity. Visual attributes may differ across items."
    )
    body["grammar"] = 'root ::= "YES" | "NO"\n'
    body["max_tokens"] = 5
    return body, pic


def grouping(rgb, items, text, model):
    return answer(set_packet(rgb, items, text, model), model)
