"""Recompute a new run, or stop at its first departure from an old refusal."""

from collections import deque
from hashlib import sha256
import json
import sys

from verify_rua_dojo import CAMERAS, ROOT


def branch(original, changed):
    """A historical trace ends at the refusal. Never invent the next frame."""
    assert original["terminal"] == "stopped" and original["action"] is None
    old, new = original["events"], changed["events"]
    assert old[-1]["event"] == "reason" and old[:-1] == new[: len(old) - 1]
    continuation = new[len(old) - 1 :]
    why = continuation[0]
    assert why["event"] in ("visibility_refusal", "tilt_refusal")
    assert why["reason"] == old[-1]["reason"]
    if changed["action"] is None:
        assert continuation[-1]["event"] == "reason"
        assert changed["terminal"] == "stopped"
    else:
        assert changed["terminal"] is None
        expected = "reveal_patch" if why["event"] == "visibility_refusal" else "transit"
        assert continuation[1]["event"] == expected
        assert changed["phase"] == (
            "expose" if expected == "reveal_patch" else "approach"
        )
    return dict(
        tick=original["tick"],
        original=why["reason"],
        events=continuation,
        proposed=changed["action"] is not None,
        next_command=changed["action"],
    )


def replay(folder, model, rows, *, prefix=False):
    sys.path[:0] = [
        str(ROOT / p) for p in ("src", "scripts/rua_stream", "scripts/rua_transfer")
    ]
    import cv2
    import numpy as np
    from rua_dojo.agent import serial
    from rua_dojo_follow.controls import packet
    from rua_vantage.controller import Controller

    cv2.setNumThreads(1)
    calls = deque(
        (e["event"], e["response"])
        for r in rows
        for e in r["events"]
        if e["event"] in ("decision", "review")
    )
    divergence = []

    def answer(*args, style="menu"):
        body, photo = packet(*args, style=style)
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        k, reply = calls.popleft()
        assert k == ("decision" if style == "menu" else "review")
        assert photo == reply["image_sha256"]
        assert sha256(raw).hexdigest() == reply["request_sha256"]
        return reply

    class Reproduction(Controller):
        def sample(self, obs):
            assert rows[self.t]["saved"] and obs["vision"]
            self.snapshots.add(self.t)

        def record(self, row):
            actual = json.loads(json.dumps(row, default=serial, allow_nan=False))
            expected = rows[self.t]
            for name in ("tick", "instruction", "state", "saved"):
                assert actual[name] == expected[name], (folder, self.t, name)
            if expected["saved"]:
                assert actual["images"] == expected["images"]
            if (
                prefix
                and self.t == len(rows) - 1
                and actual["events"] != expected["events"]
            ):
                divergence.append(branch(expected, actual))
                return
            for name in ("action", "events", "phase", "terminal"):
                assert actual[name] == expected[name], (folder, self.t, name)

    agent = Reproduction(
        model, folder, decide=answer, reconsider=lambda *a: answer(*a, style="review")
    )
    for r in rows:
        vision = {}
        if r["saved"]:
            with np.load(folder / f"rgb-{r['tick']:04d}.npz", allow_pickle=False) as d:
                assert set(d.files) == CAMERAS
                for key in CAMERAS:
                    image = d[key]
                    assert image.dtype == np.uint8 and image.shape == (480, 640, 3)
                    vision[key] = {"color": image}
        agent.step(dict(vision=vision, state=r["state"], instruction=r["instruction"]))
    assert not calls and len(divergence) <= int(prefix)
    return divergence[0] if divergence else None
