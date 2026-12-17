"""Event-triggered inference from the latest public RGB-D window. No access to scene state."""

from dataclasses import replace
import json
import time

from decide import complete, encode, parse, request
from appearance import CheckedController

MEMORY = ("endpoints", "clip", "tracks")


def packet(query, window, profile, mode):
    if mode not in MEMORY or query.holding:
        raise ValueError("Unsupported observation")
    if len(window) != 13 or any(
        b.tick - a.tick != 1 for a, b in zip(window, window[1:])
    ):
        raise ValueError("A contiguous observation window is required")
    if window[-1] is not query.current or window[0] is not query.previous:
        raise ValueError("Detached exposure")
    # Give every method the same endpoints and simulation interval. Actual
    # monotonic camera times remain in the log for wall-clock latency checks.
    first = replace(window[0], captured=query.current.captured - 600_000_000)
    params, images, notes = request(
        replace(query, previous=first), profile, "delta", "brief"
    )
    content = params["messages"][1]["content"]
    if mode == "clip":
        prefix = []
        metadata = []
        for shot in window[1:-1]:
            stamp = f"t={(shot.tick - window[0].tick) * 50} ms:"
            image, h = encode(shot)
            metadata.append(dict(tick=shot.tick, rgbd=shot.fingerprint, png=h))
            prefix.extend([{"type": "text", "text": stamp}, image])
        content[2:2] = prefix
        images[1:1] = metadata
    if mode == "tracks":
        track = {}
        latest = query.current
        for key, item in latest.regions.items():
            if item.kind != "piece":
                continue
            path = []
            for shot in window:
                sample = shot.match(item)
                if sample is None or latest.match(sample) is not item:
                    path.append(None)
                else:
                    path.append(
                        [round((a - b) * 1000) for a, b in zip(sample.xy, item.xy)]
                    )
            track[key] = path
        stamp = (
            "Camera positions of each piece relative to its current location, keyed by CURRENT tag. "
            "Each list runs from oldest to newest in 50 ms steps, [right,up] mm. null means unavailable. "
            "Small changes under 3 mm may be measurement noise. "
            + json.dumps(track, separators=(",", ":"))
        )
        content.insert(5, {"type": "text", "text": stamp})
    notes = [p["text"] for p in content if p["type"] == "text"]
    return params, images, notes


class Observer(CheckedController):
    def __init__(self, instruction, profile, *, mode, recover, guard=False):
        super().__init__(instruction, profile, infer=self.analyze, guard=guard)
        self.mode = mode
        self.recover = recover
        self.retries = 0

    def send(self):
        if self.job is not None:
            raise RuntimeError("A snapshot is still in use")
        # Snapshot before handing a job to another thread. The simulator may
        # replace all entries in the ring before inference has completed.
        self.window = tuple(self.latest)
        super().send()

    def analyze(self, query, profile, memory, syntax):
        start = time.monotonic_ns()
        params, images, notes = packet(query, self.window, profile, self.mode)
        result = complete(params, profile)
        pair = parse(result["text"], syntax)
        return dict(
            **result,
            epoch=query.epoch,
            started=start,
            ready=time.monotonic_ns(),
            captured=query.current.captured,
            holding=False,
            images=images,
            notes=notes,
            pair=pair,
        )

    def finish(self, status, actual, **kw):
        if status == "tracking_stopped" and kw.get("reason") == "Lost contact":
            self.log("contact_lost", jaw_mm=float(actual[6]) * 1000)
            if self.recover and self.retries == 0 and actual[2] > 0.115:
                # The gripper encoders report an empty grasp. Open and move
                # clear of the table. Never reuse the previous grasp point.
                self.retries += 1
                self.active = self.held = None
                self.replace(
                    actual,
                    "Contact was lost during transport. The gripper is empty. "
                    "Recheck the current image and complete the original request if possible.",
                    retreat=True,
                )
                return
        super().finish(status, actual, **kw)
