"""Optional Linux integration test, using only SkyRUA's own simulated test fixture.

Run inside the upstream test environment. This starts a temporary keyed manager
on a random loopback port. It never accepts a running service or a robot.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import tempfile
import time
from contextlib import chdir
from pathlib import Path

from native import Native


def exercise(visitor):
    api = Native(visitor.port, visitor.key, {"stack_blocks"})

    def call(target, body=None):
        path, _, query = target.partition("?")
        status, data, mime = api.dispatch(path, query, body)
        if status != 200:
            raise AssertionError((target, status, data[:250]))
        return json.loads(data) if mime.startswith("application/json") else data

    def run(url, source, output, count):
        assert call(url + "api/code", {"code": source})["ok"]
        until = time.monotonic() + 40
        while time.monotonic() < until:
            cells = call(url + "api/cells")["cells"]
            if len(cells) == count and not cells[-1].get("running"):
                assert not cells[-1].get("error"), cells[-1]
                assert cells[-1]["output"].strip() == output, cells[-1]
                return
            time.sleep(0.1)
        raise AssertionError((url, output, cells))

    assert call("/api/tasks")["tasks"]["stack_blocks"]["steps"] == 550
    assert "Stack the blocks" in call("/api/task?name=stack_blocks")["description"]
    result = call(
        "/api/start", {"task": "stack_blocks", "seed": 0, "layout": 0, "count": 2}
    )
    a, b = [r["url"] for r in result["runs"]]
    assert a != b
    for url in (a, b):
        visitor.until(url, "running")
        assert call(url + "api/frame/head.jpg?small=1")[:2] == b"\xff\xd8"
    assert len(call("/api/runs")["runs"]) == 2
    run(a, "v=39\nprint(v+3)\nrobot.look('head')", "42\n[picture attached: head]", 1)
    assert call(a + "api/picture/1.jpg")[:2] == b"\xff\xd8"
    run(b, "v=100\nprint(10*v)", "1000", 1)
    run(a, "print(v+4)", "43", 2)
    assert call(a + "api/finish", {})["ok"]
    visitor.until(a, "over")
    assert call(b + "api/state")["run"]["phase"] == "running"
    assert call(b + "api/stop", {})["ok"]
    visitor.until(b, "stopped")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "skyrua", type=Path, help="Trusted upstream source checkout (9001bff)"
    )
    args = cli.parse_args()
    sky = args.skyrua.resolve()
    if sys.platform != "linux" or not (sky / "tests/test_manager.py").is_file():
        cli.error("Use Linux and SkyRUA's complete source directory")
    sys.path[:0] = [os.fspath(sky), os.fspath(sky / "tests")]
    import pytest
    from test_manager import robodojo, runs_module, visitors

    with (
        chdir(sky),
        tempfile.TemporaryDirectory() as tmp,
        pytest.MonkeyPatch.context() as mp,
    ):
        root = robodojo.__wrapped__(Path(tmp), mp)
        # Upstream fakes the GPU capacities, but still asks the test host if
        # RAM for two Isaac instances is available. Both dummy tables are tiny.
        mp.setattr(runs_module, "ram_free_gb", lambda: 64.0)
        pool = visitors.__wrapped__(root, Path(tmp))
        try:
            visitor = next(pool)(key=secrets.token_hex(24))
            exercise(visitor)
        finally:
            next(pool, None)
    print(
        "PASS · SkyRUA FakeTable, manager, sandbox, isolated Python sessions and finish/stop"
    )


if __name__ == "__main__":
    main()
