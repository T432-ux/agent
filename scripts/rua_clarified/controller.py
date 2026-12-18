"""Keep the original transit loop and replace its two-reading function only."""

from concurrent.futures import Future
from threading import Thread

from rua_transit.controller import Controller as Transit
from . import readback


class Controller(Transit):
    def interpret(self, head, closed, current, words, model):
        result = Future()

        def invoke():
            try:
                result.set_result(readback.decide(closed, current, words, model))
            except Exception as exc:
                result.set_exception(exc)

        Thread(target=invoke, name="sim-amend-carry", daemon=True).start()
        return result
