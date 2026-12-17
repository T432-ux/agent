"""Propose visible regions before making ANY assumptions about the grasp axis."""

from dataclasses import dataclass
from hashlib import sha256
import cv2
import numpy as np

from rua_dojo.arm import Blocked, TABLE
from rua_dojo.vision import project, surface
from rua_dojo.intent import packet as labelled
from rua_panel.menu import answer


@dataclass(frozen=True)
class Region:
    box: tuple
    mask: np.ndarray
    target: tuple
    hue: float

    def dump(self):
        return dict(
            box=self.box,
            table_hint=self.target,
            area=int(self.mask.sum()),
            mask_sha=sha256(self.mask.tobytes()).hexdigest(),
        )


def support(rgb):
    if rgb.shape != (480, 640, 3) or rgb.dtype != np.uint8:
        raise Blocked("Expected the calibrated overview")
    y, x = np.indices(rgb.shape[:2], dtype=np.float32)
    poly = project(
        [
            [i, j, TABLE]
            for i, j in ((-0.52, -0.292), (0.52, -0.292), (0.52, 0.388), (-0.52, 0.388))
        ]
    )
    mask = np.zeros((480, 640), np.uint8)
    cv2.fillConvexPoly(mask, np.rint(poly).astype(np.int32), 1)
    u, v = (x - 320) / 300, (y - 200) / 200
    design = np.stack(
        [np.ones_like(x), u, v, u * v, u**2, v**2, u**3, u * v**2, u**2 * v, v**3],
        axis=2,
    )
    # Estimate the broad variation of the visible support at low spatial
    # frequency. Outliers must not dominate the fit of the supporting surface.
    sample = (mask > 0) & (x % 4 == 0) & (y % 4 == 0)
    basis = design[sample]
    values = rgb[sample].astype(float)
    stable = np.ones(len(basis))
    for _ in range(6):
        beta = np.linalg.lstsq(
            basis * stable[:, None], values * stable[:, None], rcond=None
        )[0]
        loss = np.abs(values - basis @ beta).max(1)
        stable = np.clip(1 / (1 + (loss / 22) ** 2), 0.01, 1)
    if (loss < 27).mean() < 0.38:
        raise Blocked("No identifiable table appearance")
    expected = (design @ beta).astype(np.float32)
    delta = cv2.GaussianBlur(rgb, (3, 3), 0.65).astype(np.float32) - expected
    light = np.abs(delta.mean(2))
    chroma = np.ptp(delta, axis=2)
    return mask, (light / 57) ** 2 + (chroma / 40) ** 2


def regions(rgb):
    support_mask, response = support(rgb)
    selected = (response > 1).astype(np.uint8) * support_mask
    kernel = np.ones((3, 3), np.uint8)
    selected = cv2.morphologyEx(selected, cv2.MORPH_OPEN, kernel)
    selected = cv2.morphologyEx(selected, cv2.MORPH_CLOSE, kernel)
    proposals = []
    for boundary in cv2.findContours(
        selected, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )[0]:
        box = cv2.boundingRect(boundary)
        x, y, w, h = box
        if not (cv2.contourArea(boundary) > 75 and min(w, h) >= 6 and max(w, h) <= 174):
            continue
        mask = np.zeros_like(selected)
        cv2.drawContours(mask, [boundary], -1, 1, cv2.FILLED)
        v, u = np.nonzero(mask)
        target = tuple(surface([np.mean(u), np.mean(v)], TABLE + 0.036))
        if abs(target[0]) > 0.46 or abs(target[1]) > 0.26:
            continue
        colour = np.rint(np.median(rgb[v, u], axis=0)).astype(np.uint8)
        hue = float(cv2.cvtColor(colour.reshape(1, 1, 3), cv2.COLOR_RGB2HSV)[0, 0, 0])
        proposals.append(Region(box, mask, target, hue))
    proposals = sorted(proposals, key=lambda r: -int(r.mask.sum()))[:16]
    if not proposals:
        raise Blocked("No isolated image regions")
    return {
        chr(65 + i): p for i, p in enumerate(sorted(proposals, key=lambda p: p.target))
    }


def packet(rgb, items, words, model):
    # Crop and letter keys are shared with the other menus. Here the
    # letters mark image regions only. No geometric claim has been made.
    body, pic = labelled(rgb, items, words, model, style="tags")
    body["messages"][0]["content"] = (
        "You may pick up ONE loose object with a gripper and hold it above the table. "
        "Match the entire instruction to ONE item in the live photograph. "
        "Each tile below is a close-up with its letter in a black square. "
        "The gripper will take a new 3D measurement after you choose. "
        "Use only the letter of the requested object, not a nearby object's label. "
        "Reply X if the item is missing, ambiguous, or the request needs another action."
    )
    allowed = [*items, "X"]
    body.update(max_tokens=4, grammar="root ::= [" + "".join(allowed) + "]\n")
    return body, pic


def identify(rgb, items, words, model):
    return answer(packet(rgb, items, words, model), model)
