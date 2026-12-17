"""Compare delayed and immediate routing under identical simultaneous residency."""

from concurrent.futures import ThreadPoolExecutor
from runtime import Controller
from decide import decide

# First observation, correction, allow independent calls, retain the original camera cue.
POLICIES = {
    "small": ("4b", "4b", False, False),
    "large": ("27b", "27b", False, False),
    "serial": ("27b", "4b", False, False),
    "overlap": ("27b", "4b", True, False),
    "retain": ("27b", "4b", True, True),
    "cached": ("4b", "4b", False, True),
}


def infer(query, profile, memory, syntax):
    return dict(**decide(query, profile, memory, syntax), profile=profile)


class Router(Controller):
    """The old response is logged in submission order. It cannot reach accept()."""

    def __init__(self, instruction, policy, *, model=infer):
        initial, self.next, self.immediate, self.retain = POLICIES[policy]
        super().__init__(instruction, initial, infer=model)
        if self.immediate:
            self.pool.shutdown()
            self.pool = ThreadPoolExecutor(max_workers=2)
        self.retired = []
        self.anchor = None

    def replace(self, actual, feedback, *, retreat=False):
        new_message = self.input_changed
        super().replace(actual, feedback, retreat=retreat)
        if (
            new_message
            and self.immediate
            and self.job is not None
            and self.profile != self.next
        ):
            index = len(self.requests)
            self.log("retire", request=index)
            self.retired.append((index, self.job))
            self.requests.append(None)
            self.job = None

    def send(self):
        if self.anchor is None:
            self.anchor = self.latest[0]
        if len(self.speech) > 1:
            self.profile = self.next
        # The input is snapshotted synchronously by Controller.send(). Restore
        # the live ring immediately; no older command or goal is retained.
        previous = self.latest[0]
        if self.retain and len(self.speech) > 1:
            self.latest[0] = self.anchor
        try:
            super().send()
        finally:
            self.latest[0] = previous

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=False)
        for index, job in self.retired:
            self.requests[index] = job.result()
