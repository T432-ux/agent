"""Exercise the local simulator console from a fresh session. No robot or remote URL."""

import argparse
import base64
import json
from time import monotonic, sleep
from urllib.request import build_opener, ProxyHandler, Request
from urllib.error import HTTPError


def check(port, language):
    url = f"http://127.0.0.1:{port}"
    local = build_opener(ProxyHandler({}))

    def frame():
        with local.open(url + "/frame", timeout=2) as r:
            return json.load(r)

    def send(command, error=0, *, origin=url):
        body = json.dumps(command).encode()
        req = Request(
            url + "/input", body, {"Origin": origin, "Content-Type": "application/json"}
        )
        try:
            with local.open(req, timeout=2) as r:
                assert not error and json.load(r) == {"accepted": True}
        except HTTPError as failure:
            if not error or failure.code != error:
                raise

    def wait_for(test, timeout=3):
        start = monotonic()
        while True:
            f = frame()
            if test(f):
                return f
            if monotonic() - start > timeout:
                raise TimeoutError((f["phase"], f["pose"], f["events"]))
            sleep(0.03)

    def reset():
        send({"key": "reset"})
        return wait_for(
            lambda r: r["phase"] == "idle" and r["seq"] >= 3 and not r["events"]
        )

    with local.open(url + "/", timeout=2) as r:
        assert "Agent-RUA" in r.read().decode()
    send({"key": "invalid"}, 400)
    send({"key": "x+", "text": "mix"}, 400)
    send({"jog": "open"}, 400)
    send({"key": "x+"}, 403, origin="null")
    first = reset()
    assert first["model"] == language
    for key in ("overhead", "front", "wrist"):
        assert base64.b64decode(first[key], validate=True).startswith(b"\xff\xd8")
    for i, k in enumerate(("x", "y", "z", "roll", "pitch", "yaw")):
        start = frame()["pose"][i]
        send({"key": k + "+"})
        wait_for(lambda r: abs(r["pose"][i] - start - (15 if i < 3 else 5)) < 0.4)
        send({"key": k + "-"})
        wait_for(lambda r: abs(r["pose"][i] - start) < 0.5)
    send({"jog": "y+"})
    wait_for(lambda r: abs(r["pose"][1] + 207) < 0.3)
    send({"jog": "yaw-"})
    wait_for(lambda r: abs(r["pose"][5] + 1) < 0.3)
    send({"key": "close"})
    wait_for(lambda r: r["gap"] < 6)
    send({"key": "open"})
    wait_for(lambda r: r["gap"] > 90)
    send({"key": "stop"})
    hold = wait_for(lambda r: r["stopped"])
    send({"key": "x+"})
    after = wait_for(lambda r: r["seq"] > hold["seq"] + 7)
    assert abs(after["pose"][0] - hold["pose"][0]) < 0.5 and after["stopped"]
    print("Camera streams, axes, fine steps, gripper, stop and latch OK", flush=True)
    reset()
    if not language:
        send({"text": "move"}, 400)
        return
    send({"text": "Put the green piece in the purple tray."})
    wait_for(lambda r: r["phase"] == "approach", 6)
    send({"text": "Change that. Take the blue piece instead. Keep the destination."})
    update = wait_for(lambda r: r["epoch"] >= 1)
    last = wait_for(
        lambda r: (
            r["phase"] in ("verified", "unconfirmed", "abstained") or r["stopped"]
        ),
        15,
    )
    print(
        "Replan",
        update["input_ms"],
        "ms to poll",
        last["phase"],
        last["events"],
        flush=True,
    )
    assert last["phase"] == "verified" and last["epoch"] >= 1
    assert any(e[1] == "interrupt" for e in last["events"])
    reset()
    send({"text": "Put the green piece in the yellow tray."})
    elevated = wait_for(lambda r: r["phase"] == "carry", 10)
    send({"key": "stop"})
    hold = wait_for(lambda r: r["stopped"])
    late = wait_for(lambda r: r["seq"] > hold["seq"] + 12)
    assert late["stopped"] and abs(elevated["gap"] - late["gap"]) < 1
    assert late["phase"] == "operator_stop" and late["pose"][2] > 140
    print(
        "Stop while carrying",
        elevated["gap"],
        "->",
        late["gap"],
        "mm, latched",
        flush=True,
    )
    reset()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18748)
    parser.add_argument("--model", choices=["4b", "27b"])
    args = parser.parse_args()
    check(args.port, args.model)
