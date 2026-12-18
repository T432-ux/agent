"""Independent appearance veto for large changes at the calibrated jaw centre."""

import numpy as np
from rua_dojo.arm import Blocked


def consistency(closed, now):
    if any(p.shape != (480, 640, 3) or p.dtype != np.uint8 for p in (closed, now)):
        raise Blocked("Missing calibrated wrist pair")

    # The inner pad area has a fixed optical projection in the jaw frame.
    # Require agreement in several patches, not one background pixel.
    def core(view):
        return view[202:426, 220:420].astype(np.int16)

    delta = np.mean(abs(core(closed) - core(now)), axis=2)
    tiles = np.median(delta.reshape(4, 56, 4, 50), axis=(1, 3))
    p50, p80 = map(float, np.percentile(delta, (50, 80)))
    stable = int(np.count_nonzero(tiles <= 22))
    return dict(
        stable=p50 <= 16 and p80 <= 32 and stable >= 13,
        patches=stable,
        median=round(p50, 3),
        upper=round(p80, 3),
    )
