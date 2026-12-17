"""Decode the chosen public camera stream only, without using task labels or state."""

from contextlib import contextmanager
from functools import lru_cache
import cv2
import h5py
import numpy as np

from windows import indices


@contextmanager
def wrist(folder, recordings):
    @lru_cache(maxsize=100)
    def decode(index, side, frame):
        with h5py.File(folder / recordings[index]["path"], "r") as h:
            stream = h[f"vision/cam_{side}_wrist/colors"]
            encoded = np.frombuffer(stream[frame], dtype=np.uint8)
        image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
        if image is None or len(image.shape) != 3:
            raise ValueError("Invalid camera image")
        image.setflags(write=False)
        return image

    def retrieve(item):
        # The worker sees five sampled images only. Never pass
        # the selected state, file name, robot, time index or expected code.
        return [
            decode(item["file"], item["side"], i)
            for i in indices(item["end"], item["span"])
        ]

    try:
        yield retrieve
    finally:
        decode.cache_clear()
