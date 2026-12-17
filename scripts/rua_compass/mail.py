"""Submit at most one outstanding request without blocking the simulated servo."""

from concurrent.futures import ThreadPoolExecutor
import time
from rua_relative.episode import WAIT, verify_reply
from rua_relative.pairs import identifier

PERIOD_NS = 50_000_000


class Inbox:
    def __init__(self, ask, *, paced=False):
        self.ask = ask
        self.period = PERIOD_NS if paced else None
        self.start = []
        self.command = []
        self.executor = ThreadPoolExecutor(max_workers=1) if paced else None
        self.future = None
        self.request = None

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        if self.executor:
            self.executor.shutdown(wait=True)

    def before(self, tick):
        if self.period:
            if tick:
                delay = (self.start[-1] + self.period - time.monotonic_ns()) / 1e9
                if delay > 0:
                    time.sleep(delay)
            self.start.append(time.monotonic_ns())

    def issue(self):
        if self.period:
            self.command.append(time.monotonic_ns())

    def send(self, tick, payload, picture):
        if self.request is not None:
            raise ValueError("Only one pending language decision is supported")
        self.request = dict(tick=tick, request=identifier(payload), picture=picture)
        if self.executor:
            self.future = self.executor.submit(self.ask, payload)
        else:
            self.request["reply"] = verify_reply(
                self.ask(payload), self.request["request"]
            )

    def ready(self, tick):
        item = self.request
        if item is None:
            return None
        if self.executor and "reply" not in item:
            if not self.future.done():
                return None
            item["reply"] = verify_reply(self.future.result(), item["request"])
        if not self.period and tick < item["tick"] + WAIT:
            return None
        item.setdefault("read", tick)
        return item["reply"]["text"]

    def finish(self):
        if self.request and "reply" not in self.request:
            # The control loop is already terminal. Archive a late reply,
            # without granting it permission to resume an old instruction.
            self.request["reply"] = verify_reply(
                self.future.result(), self.request["request"]
            )
        return self.request

    def trace(self):
        if self.period:
            return dict(starts=self.start, commands=self.command, period_ns=self.period)
        return None
