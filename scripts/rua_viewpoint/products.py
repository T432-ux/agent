"""Pair an original region with registered side evidence. No class or texture lookup."""

from dataclasses import dataclass
from io import BytesIO
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from choose import packet
from sensing import Frame, View


def region(frame, p, table):
    """Select visible samples in a support prism using optical depth and calibration."""
    c, s = math.cos(p.yaw), math.sin(p.yaw)
    axes = np.array([[c, -s], [s, c]])
    # Pad narrow caps so their wider visible bodies can still be read.
    half = np.array([p.length, p.width]) * 0.5 + 0.005
    if p.top - table > 1.7 * p.width:
        half = np.maximum(half, 0.039)
    low, high = table + 0.003, p.top + 0.004
    corners = np.array(
        [
            [*(p.xy + axes @ (half * (a, b))), z]
            for a in (-1, 1)
            for b in (-1, 1)
            for z in (low, high)
        ]
    )
    rays = ((corners - frame.T[:3, 3]) @ frame.T[:3, :3]) @ frame.K.T
    if not np.all(np.isfinite(rays)) or (rays[:, 2] <= 0).any():
        return None
    uv = rays[:, :2] / rays[:, 2:]
    left, top = np.maximum(np.floor(uv.min(0)).astype(int), 0)
    right, bottom = np.minimum(np.ceil(uv.max(0)).astype(int), frame.depth.shape[::-1])
    if left >= right or top >= bottom:
        return None
    K = frame.K.copy()
    K[:2, 2] -= left, top
    box = np.s_[top:bottom, left:right]
    crop = Frame(frame.rgb[box], frame.depth[box], K, frame.T, frame.step)
    xyz = crop.points()
    rel = np.abs((xyz[:, :, :2] - p.xy) @ axes)
    select = (rel <= half).all(2) & (xyz[:, :, 2] > low) & (xyz[:, :, 2] <= high)
    if select.sum() < 80:
        return None
    v, u = np.nonzero(select)
    data = crop.rgb.copy()
    data[~select] = (36, 38, 39)
    result = Image.fromarray(data[v.min() : v.max() + 1, u.min() : u.max() + 1])
    if (
        p.length > 1.45 * p.width
        and p.top - table < p.width
        and result.height > result.width
    ):
        result = result.transpose(Image.Transpose.ROTATE_270)
    return result


@dataclass(frozen=True)
class Paired(View):
    side: Frame | None

    def detail(self, close):
        """One code per card. Missing depth evidence never becomes a substitute crop."""
        if self.side is not None and (
            self.side.step != self.frame.step or np.allclose(self.side.T, self.frame.T)
        ):
            raise ValueError("Need distinct, simultaneous calibrated views")
        # Keep identical front pixels and public refs from the one-view baseline.
        front = Image.open(BytesIO(super().detail(close)))
        columns = min(4, len(self.patches))
        cell, height = 340, 224
        sheet = Image.new(
            "RGB",
            (cell * columns, height * math.ceil(len(self.patches) / columns)),
            "#101214",
        )
        draw = ImageDraw.Draw(sheet)
        font = ImageFont.load_default(size=26)
        for i, (key, p) in enumerate(self.patches.items()):
            col, row = i % columns, i // columns
            x, y = col * cell, row * height
            draw.rectangle((x + 3, y + 3, x + cell - 4, y + height - 4), fill="#242627")
            draw.text(
                (x + cell // 2, y + 20), key, anchor="mm", fill="#ffed65", font=font
            )
            a, b = col * 240, row * 240
            original = front.crop((a, b + 36, a + 240, b + 236))
            bg = np.asarray(original)
            v, u = np.nonzero(np.any(bg != (36, 38, 39), axis=2))
            if len(u):
                original = original.crop(
                    (int(u.min()), int(v.min()), int(u.max() + 1), int(v.max() + 1))
                )
            other = original if self.side is None else region(self.side, p, self.table)
            for j, patch in enumerate((original, other)):
                if patch is None:
                    continue
                scale = min(
                    (cell // 2 - 12) / patch.width, (height - 50) / patch.height
                )
                crop = patch.resize(
                    (
                        max(1, round(scale * patch.width)),
                        max(1, round(scale * patch.height)),
                    ),
                    Image.Resampling.LANCZOS,
                )
                sheet.paste(
                    crop,
                    (
                        x + j * cell // 2 + (cell // 2 - crop.width) // 2,
                        y + 39 + (height - 44 - crop.height) // 2,
                    ),
                )
        stream = BytesIO()
        sheet.save(stream, format="PNG")
        return stream.getvalue()


def payload(view, close, instruction, profile):
    data = view.detail(close)
    params = packet(instruction, data, view.patches, profile, 0)
    params["messages"][0]["content"] = (
        "One yellow code per card. The left and right photos within that card show the same item "
        "and may be identical or show different angles. Read both photos. "
        + params["messages"][0]["content"]
    )
    return data, params
