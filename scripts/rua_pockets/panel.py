"""Allow an operator to address a measured part of a container, including abstention."""

from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from serve_models import endpoint
from servo import Refusal


GUIDE = (
    "The raised camera is looking straight down on an open organizer. "
    "Each yellow letter marks ONE opening you can choose. "
    "Screen left is LEFT and screen right is RIGHT. "
    "Up is the BACK, down is the FRONT. "
    "Choose the single opening specified by the user. "
    "Return X for cancel, a missing opening, or uncertainty. Only the letter."
)


def directions(areas):
    """Find unique spatial extrema. Never assign a tied direction."""
    if len(areas) < 2:
        raise Refusal("Need separate openings")
    names = {}
    for name, axis, sign in (
        ("FRONT", 0, 1),
        ("BACK", 0, -1),
        ("RIGHT", 1, 1),
        ("LEFT", 1, -1),
    ):
        order = sorted((sign * p.center[axis], k) for k, p in areas.items())
        if order[-1][0] - order[-2][0] >= 0.015:
            names.setdefault(order[-1][1], []).append(name)
    return {k: " ".join(names.get(k, [])) for k in areas}


def display(frame, areas):
    """Project conservative outlines at the measured rim. Show the front-camera axes."""
    if not np.allclose(
        frame.T[:3, :3], [[0, -1, 0], [-1, 0, 0], [0, 0, -1]], atol=0.07
    ):
        raise Refusal("Top view not aligned with the workspace")
    if any(p.step != frame.step for p in areas.values()):
        raise Refusal("Stale aperture overlay")
    picture = Image.fromarray(frame.rgb).transpose(Image.Transpose.ROTATE_180)
    w, h = picture.size
    picture = picture.resize((w * 2, h * 2), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(picture)
    font = ImageFont.load_default(size=30)

    def project(x, y, z):
        v = frame.K @ (frame.T[:3, :3].T @ ([x, y, z] - frame.T[:3, 3]))
        if not np.isfinite(v).all() or v[2] < 0.08:
            raise Refusal("Invalid aperture projection")
        u, v = 2 * (np.array([w, h]) - v[:2] / v[2])
        if not (0 <= u < w * 2 and 0 <= v < h * 2):
            raise Refusal("Partial aperture projection")
        return round(u), round(v)

    for k, p in areas.items():
        c, s = math.cos(p.yaw), math.sin(p.yaw)
        ext = np.array([[c, -s], [s, c]]) * [p.length, p.width] * 0.45
        corners = [
            project(*(p.center + ext @ a), p.wall)
            for a in ((-1, -1), (-1, 1), (1, 1), (1, -1))
        ]
        draw.polygon(corners, outline="#ffe565", width=3)
        x, y = project(*p.center, p.wall)
        draw.rounded_rectangle(
            (x - 20, y - 20, x + 20, y + 20), radius=7, fill="#181919"
        )
        draw.text((x, y), k, fill="#ffe565", anchor="mm", font=font)
    buf = BytesIO()
    picture.save(buf, format="PNG")
    return buf.getvalue()


def packet(frame, areas, instruction, profile, mode):
    if mode not in ("labels", "buttons"):
        raise ValueError("Unknown panel")
    if not instruction.strip() or any(
        len(k) != 1 or k not in "ABCDEFGHIJ" for k in areas
    ):
        raise ValueError("Invalid operator input")
    data = display(frame, areas)
    uri = "data:image/png;base64," + b64encode(data).decode("ascii")
    hints = directions(areas)
    text = "Request: " + instruction
    if mode == "buttons":
        text += "\nMeasured buttons:\n" + "\n".join(
            f"{k}  {v or 'interior'}" for k, v in hints.items()
        )
    body = dict(
        model=endpoint(profile)[0],
        messages=[
            dict(role="system", content=GUIDE),
            dict(
                role="user",
                content=[
                    dict(type="image_url", image_url=dict(url=uri)),
                    dict(type="text", text=text),
                ],
            ),
        ],
        grammar="root ::= [" + "".join(areas) + "X]\n",
        temperature=0,
        seed=42,
        max_tokens=4,
        stream=True,
        stream_options={"include_usage": True},
    )
    return body, sha256(data).hexdigest(), hints
