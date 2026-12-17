"""Interact with the exact raster pad used for simulation-only screen trials."""

import argparse
import base64
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import signal
import sys
import threading
import time

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "rua_console"))
from console import Bus, Handler, service  # noqa: E402
from challenges import panel  # noqa: E402
from control import limit  # noqa: E402
from interlock import Output  # noqa: E402
from driver import Pilot  # noqa: E402
from observe import measure  # noqa: E402
from pad import buttons, hit, press, render  # noqa: E402
from reader import MODES  # noqa: E402
from serve_models import PROFILES  # noqa: E402
from world import Layout, World, HZ, HOME, LO, HI  # noqa: E402

VIEWS = {
    "/": ("screen.html", "text/html"),
    "/screen.css": ("screen.css", "text/css"),
    "/screen.js": ("screen.js", "text/javascript"),
}


class ScreenHandler(Handler):
    def do_GET(self):
        if not self.local():
            self.send_error(403)
        elif self.path in VIEWS:
            name, media = VIEWS[self.path]
            self.emit((HERE / name).read_bytes(), media + "; charset=utf-8")
        elif self.path == "/frame":
            super().do_GET()
        else:
            self.send_error(404)


class Operator(Bus):
    layout = None

    def post(self, entry):
        if not isinstance(entry, dict) or len(entry) != 1:
            raise ValueError("One interaction expected")
        k, v = next(iter(entry.items()))
        if k == "text":
            return super().post(entry)
        if k == "control" and v in ("reset", "stop"):
            return super().post({"key": v})
        if (
            k not in ("click", "key")
            or not isinstance(v, list)
            or len(v) != {"click": 4, "key": 3}[k]
        ):
            raise ValueError("Invalid command")
        seed = v[0]
        if type(seed) is not int or seed != self.layout:
            raise ValueError("The controls have changed")
        if k == "key":
            b = next((b for b in buttons(seed) if b.key == v[1]), None)
            if not b:
                raise ValueError("Key not found")
            x, y = b.center
        else:
            x, y = v[1:3]
        n = v[-1]
        b = hit(seed, x, y)
        if b.action == "stop":
            return super().post({"key": "stop"})
        if type(n) is not int or not 1 <= n <= 9:
            raise ValueError("Step count must be 1 to 9")
        with self.lock:
            if self.inbox:
                raise ValueError("Waiting for previous click")
            self.inbox.append(("press", (seed, x, y, n), time.monotonic_ns()))


def interact(bus, mode, case):
    seed = bus.layout = case["seed"]
    output = Output()
    command, goal = np.array(HOME), np.array(HOME)
    pilot = None
    idle = []
    stopped = False
    last = ""
    phase = "可手动操作"
    notice = "模型仅读取控制画面和文字消息" if bus.model else "手动模式"
    n = 0

    def retire_worker(worker):
        # A retired response cannot control the new session, even if the
        # inference service disappeared before the response completed.
        try:
            worker.close()
        except (ValueError, RuntimeError, OSError, TimeoutError):
            pass

    def retire():
        nonlocal pilot
        if pilot:
            idle.append(pilot)
            pilot = None

    try:
        with World(Layout.parse(case["scene"])) as w:
            deadline = time.monotonic()
            while not bus.closed.is_set():
                for old in idle[:]:
                    if not old.job or old.job.done():
                        retire_worker(old)
                        idle.remove(old)
                actual = w.read()
                shot = measure(w.clock, time.monotonic_ns(), w.view())
                entry = bus.poll()
                msg = None
                if entry:
                    k, data, when = entry
                    if k == "key" and data == "reset":
                        return
                    if k == "key" and data == "stop":
                        retire()
                        stopped = True
                        goal = np.clip(actual, LO, HI)
                        if command[-1] < 0.010 and actual[-1] > 0.014:
                            goal[-1] = command[-1]
                        command = goal.copy()
                        phase = "已停止，请重置后继续"
                        notice = "已锁定当前位姿"
                    elif not stopped:
                        if k == "press" and data[0] == seed:
                            if pilot:
                                goal = command.copy()
                            retire()
                            b, goal = press(goal, *data)
                            last = (
                                b.action.upper()
                                + "   x"
                                + str(data[-1] if b.action[-1] in "+-" else 1)
                            )
                            notice = "手动按键 " + b.key + "    " + last
                            phase = "手动操作"
                        elif k == "text":
                            if not pilot or pilot.terminal:
                                retire()
                                pilot = Pilot(seed, bus.model, mode)
                                pilot.command = command.copy()
                                pilot.goal = goal.copy()
                                pilot.last = last
                                n = 0
                            msg = data, when
                            notice = "收到指令    " + data
                wrist = w.view("wrist", False)
                if pilot and not pilot.terminal:
                    try:
                        command = pilot.step(shot, lambda: wrist, actual, msg)
                        goal = pilot.goal.copy()
                        last = pilot.last
                        phase = "读取屏幕" if pilot.job else "执行按键"
                        for ev in pilot.events[n:]:
                            if ev["kind"] == "press":
                                q = pilot.requests[ev["index"]]
                                label = (
                                    q["text"][0]
                                    if mode == "axis"
                                    else q["text"][-2:].strip()
                                )
                                notice = f"模型  {label}    {ev['action']} × {ev['requested']}    完整响应 {(q['end'] - q['sent']) / 1e6:.0f} ms"
                            elif ev["kind"] == "veto":
                                notice = "读数与拟按键不一致，未执行，等待重新读图"
                            elif ev["kind"] == "stale":
                                notice = "指令已更新，上一条回复已丢弃"
                        n = len(pilot.events)
                        if pilot.terminal:
                            phase = {
                                "done": "模型已确认",
                                "stop": "模型停止",
                                "budget": "达到决策上限",
                            }.get(pilot.terminal, "跟踪停止")
                            stopped = pilot.terminal not in ("done",)
                    except (ValueError, RuntimeError, OSError, TimeoutError):
                        retire()
                        stopped = True
                        phase = "推理出错，已停止"
                        goal = command.copy()
                else:
                    command = limit(command, goal)
                image = render(shot, wrist, actual, goal, seed, last)
                frame = dict(
                    screen=base64.b64encode(image).decode("ascii"),
                    phase=phase,
                    event=notice,
                    layout=seed,
                    model=bus.model,
                )
                bus.frame = json.dumps(
                    frame, ensure_ascii=False, separators=(",", ":")
                ).encode()
                command, blocked, _ = output.step(
                    bus, w, command, automated=pilot is not None
                )
                if blocked:
                    goal = command.copy()
                    if pilot:
                        pilot.command = command.copy()
                        pilot.goal = goal.copy()
                    notice = "收到更新，已暂缓旧按键"
                deadline = max(deadline + 1 / HZ, time.monotonic())
                bus.closed.wait(max(0, deadline - time.monotonic()))
    finally:
        retire()
        for old in idle:
            retire_worker(old)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", choices=PROFILES)
    ap.add_argument("--mode", choices=MODES, default="pixels")
    ap.add_argument("--server", type=Path)
    ap.add_argument("--port", type=int, default=18749)
    a = ap.parse_args()
    if a.server and not a.model:
        ap.error("Provide a model for a verified inference server")
    bus = Operator(a.model)
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, lambda *_: bus.closed.set())
    with (
        ThreadingHTTPServer(("127.0.0.1", a.port), ScreenHandler) as server,
        service(a.model, a.server),
    ):
        server.bus = bus
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        cases = [
            c
            for split in ("dev", "test")
            for c in panel(split)
            if c["family"] == "translation"
        ]
        print(f"Simulated pad on http://127.0.0.1:{server.server_port}/", flush=True)
        i = 0
        try:
            while not bus.closed.is_set():
                interact(bus, a.mode, cases[i % len(cases)])
                i += 1
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    main()
