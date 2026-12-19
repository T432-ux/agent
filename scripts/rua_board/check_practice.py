"""Exercise real local physics, dual cold boot, revocation and injected model replies.

No downloaded model or native simulator needed. The language test only checks
message routing with an injected response. It is not a model evaluation.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import patch

from practice import TASKS, Practice, Superseded


@contextmanager
def table(task="orange_purple", seed=0, layout=0, model=None):
    session = Practice(task, seed, layout, model=model)
    try:
        assert session.ready.wait(15), "Startup timeout"
        assert not session.error, session.error
        yield session
    finally:
        session.interrupt(True)
        session.thread.join(timeout=20)
        assert not session.thread.is_alive()


def play(case):
    name, seed, layout = case
    with table(*case) as session:
        token = session.begin("smoke test · local place")["token"]
        target = {"pick": session.spec["pick"], "tray": session.spec["tray"]}
        result = session.request("place", target, token)
        session.complete(token, "", "", [])
        assert result.get("success") and result["score"] == 100, (case, result)
        assert result["steps"] == len(session.motion)
        assert session.status(since="1").get("history") is None
        assert len(session.status(export=True)["history"]) == 1
        json.dumps(session.status(export=True), allow_nan=False)
        print(
            f"Local MuJoCo · {name} · S{seed} L{layout} · {result['steps']} steps",
            flush=True,
        )


def until(predicate):
    end = time.monotonic() + 12
    while not predicate():
        if time.monotonic() > end:
            raise TimeoutError("Simulation did not reach the expected state")
        time.sleep(0.03)


def interrupt():
    with table() as session, ThreadPoolExecutor(max_workers=1) as worker:
        token = session.begin("robot.wait(230)")["token"]
        pending = worker.submit(session.request, "wait", {"steps": 230}, token)
        until(lambda: len(session.motion) >= 3)
        session.interrupt()
        count = len(session.motion)
        for action in (
            pending.result,
            lambda: session.request("home", {}, token),
            lambda: session.complete(token, "", "", []),
        ):
            try:
                action()
            except Superseded:
                continue
            raise AssertionError("A revoked cell was admitted")
        assert len(session.motion) == count
        assert session.request("manual", {"key": "x+", "fine": True})["seq"] > count


def text_route():
    # The console sets up the stream module path when practice is imported.
    import decide

    started = threading.Event()
    release = threading.Event()
    calls = []

    def response(params, profile):
        assert profile == "4b"
        now = time.monotonic_ns()
        calls.append(params)
        if len(calls) == 1:
            started.set()
            assert release.wait(5)
        return {
            "text": "XX",
            "sent": now,
            "first": now,
            "end": time.monotonic_ns(),
            "input_tokens": 1,
            "output_tokens": 1,
            "request_sha256": "0" * 64,
        }

    with patch.object(decide, "complete", response), table(model="4b") as session:
        session.request("text", {"words": "移动到紫色托盘"})
        assert started.wait(8), session.status()
        session.request("text", {"words": "取消移动"})
        until(
            lambda: any(
                x[1] == "interrupt" for x in session.model_stats.get("marks", [])
            )
        )
        release.set()
        until(lambda: len(calls) == 2 and not session.is_model)
        assert not session.error, session.error
        assert any(x[1] == "stale" for x in session.model_stats["marks"]), (
            session.model_stats
        )
        session.interrupt()
        session.request("text", {"words": "不要移动"})
        until(lambda: len(calls) == 3 and not session.is_model)
        assert not session.error
        json.dumps(session.status(), allow_nan=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--all", action="store_true", help="Six tasks in three seed/layout pairs"
    )
    args = parser.parse_args()
    positions = [(0, 0), (1, 7), (2, 35)] if args.all else [(0, 0)]
    cases = [(name, seed, layout) for seed, layout in positions for name in TASKS]
    if not args.all:
        cases = cases[:2]
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(play, cases))
    interrupt()
    text_route()
    print(
        f"PASS · {len(cases)} practice scenarios, stale command checks and injected replies"
    )
