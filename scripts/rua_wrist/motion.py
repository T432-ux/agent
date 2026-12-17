"""Estimates from wrist pixels only. The fingers approach each other horizontally."""

import cv2
import numpy as np

from gaps import reduce


def pads(bgr):
    # Use a band across both jaw pads on the wrist image. Normalize scale
    # so camera resolution does not change the units of horizontal motion.
    frame = cv2.resize(bgr, (640, 480), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 1.2)
    return (90 - gray[325:455].astype(np.float32)).clip(0, 55)


def estimate(a, b):
    # Horizontal translation of each finger's dark pad separately. Use only
    # the overlapping part of the image. Comparing a mirror pair admits
    # common shifts of the wrist without assigning them to the jaws.
    def offset(left, right):
        search = right[:, :400]
        reference = left[:, 110:290]
        quality = cv2.matchTemplate(search, reference, cv2.TM_CCORR_NORMED)[0]
        best = int(quality.argmax())
        return (best - 110, float(quality[best]))

    lo, ls = offset(a, b)
    ro, rs = offset(a[:, ::-1], b[:, ::-1])
    return dict(left=lo, right=-ro, confidence=[ls, rs])


def measure(views):
    sequence = [pads(f) for f in views]
    samples = [estimate(a, b) for a, b in zip(sequence, sequence[1:])]
    # Both views of a parallel jaw constrain the same motion. Favor
    # the more reliable edge if the two sides disagree considerably.
    return reduce(samples)
