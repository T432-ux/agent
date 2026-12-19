"""Loopback web console for a simulated Cartesian arm. No native robot adapter."""

import argparse
import base64
from collections import deque
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import ProxyHandler, build_opener
from urllib.error import URLError

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [
    str(ROOT / "scripts/rua_stream"),
    str(ROOT / "scripts/rua_transfer"),
    str(ROOT / "src"),
]
from control import BUTTONS, button, limit  # noqa: E402
from interlock import Output  # noqa: E402
from observe import measure  # noqa: E402
from runtime import Controller  # noqa: E402
from serve_models import PROFILES, endpoint, verify  # noqa: E402
from world import HI, HOME, HZ, LO, Item, Layout, World  # noqa: E402

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/panel.css": ("panel.css", "text/css; charset=utf-8"),
    "/panel.js": ("panel.js", "text/javascript; charset=utf-8"),
}
DEMO = Layout(
    (
        Item("orange", (-0.204, -0.04), (0.021, 0.028, 0.024), -0.13),
        Item("green", (-0.012, -0.078), (0.024, 0.024, 0.025), 0, "cylinder"),
        Item("blue", (0.195, -0.031), (0.019, 0.031, 0.025), 0.25),
    ),
    (Item("purple", (-0.156, 0.153)), Item("yellow", (0.16, 0.153))),
)


@contextmanager
def service(model, existing):
    if model is None:
        yield
        return
    if existing:
        verify(model, existing)
        yield
        return
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp) / "server"
        log = Path(tmp) / "inference.log"
        launcher = ROOT / "scripts/rua_transfer/serve_models.py"
        url = endpoint(model)[1].removesuffix("/v1") + "/health"
        local = build_opener(ProxyHandler({}))
        with log.open("xb") as out:
            process = subprocess.Popen(
                [sys.executable, "-B", launcher, "--out", directory, "--model", model],
                stdout=out,
                stderr=subprocess.STDOUT,
            )
            try:
                for _ in range(600):
                    if process.poll() is not None:
                        raise RuntimeError(log.read_text()[-800:])
                    if (directory / "llama.pid").is_file():
                        try:
                            with local.open(url, timeout=0.4) as r:
                                if r.status == 200:
                                    break
                        except (URLError, TimeoutError):
                            pass
                    time.sleep(0.25)
                else:
                    raise TimeoutError("Local model did not become ready")
                verify(model, directory / "server.json")
                yield
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()


def jpeg(rgb):
    ok, img = cv2.imencode(
        ".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 86]
    )
    if not ok:
        raise ValueError("Camera encoder failed")
    return base64.b64encode(img).decode("ascii")


class Bus:
    """The simulator owns state. HTTP handlers exchange bounded, simulation-only messages."""

    def __init__(self, model):
        self.model = model
        self.inbox = deque()
        self.lock = threading.Lock()
        self.frame = b""
        self.closed = threading.Event()

    def post(self, command):
        if not isinstance(command, dict) or len(command) != 1:
            raise ValueError("One command expected")
        key, value = next(iter(command.items()))
        if key == "text":
            if (
                not self.model
                or not isinstance(value, str)
                or not 0 < len(value.strip()) <= 320
            ):
                raise ValueError("Invalid instruction or no model loaded")
        elif key == "jog":
            if value not in BUTTONS[:-3]:
                raise ValueError("A fine step must be on a single axis")
        elif key != "key" or value not in (*BUTTONS, "reset"):
            raise ValueError("Unknown simulated input")
        with self.lock:
            if key == "key" and value in ("reset", "stop"):
                self.inbox.clear()
            elif key == "jog" and self.inbox:
                raise ValueError("Wait for the previous step")
            elif len(self.inbox) >= 6:
                raise ValueError("Input queue full")
            self.inbox.append((key, value, time.monotonic_ns()))

    def poll(self):
        with self.lock:
            return self.inbox.popleft() if self.inbox else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def local(self):
        port = self.server.server_port
        return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def emit(self, body, media, status=200):
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'",
        )
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if not self.local():
            self.send_error(403)
        elif self.path in STATIC:
            file, mime = STATIC[self.path]
            self.emit((HERE / file).read_bytes(), mime)
        elif self.path == "/frame":
            frame = self.server.bus.frame
            self.emit(frame or b"{}", "application/json", 200 if frame else 503)
        else:
            self.send_error(404)

    def do_POST(self):
        if (
            not self.local()
            or self.path != "/input"
            or self.headers.get("Content-Type") != "application/json"
            or self.headers.get("Origin") != "http://" + self.headers.get("Host", "")
        ):
            self.send_error(403)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                raise ValueError("Invalid message size")
            self.server.bus.post(json.loads(self.rfile.read(size)))
        except (ValueError, TypeError):
            self.emit(b'{"accepted":false}', "application/json", 400)
            return
        self.emit(b'{"accepted":true}', "application/json")


class Session:
    """Never block camera acquisition on a superseded inference."""

    def __init__(self, bus):
        self.bus = bus
        self.output = Output()
        self.agent = None
        self.retired = []
        self.marks = deque(maxlen=7)
        self.window = deque(maxlen=12)
        self.goal = np.array(HOME)
        self.command = self.goal.copy()
        self.phase = "idle"
        self.latency = None
        self.response = None
        self.stopped = False
        self.epoch = 0

    def freeze_motion(self, actual):
        # Preserve closing pressure on a held object. Stopping the Cartesian
        # axes must not implicitly release the grasp.
        target = np.clip(actual, LO, HI)
        if self.command[-1] <= 0.009 and actual[-1] >= 0.014:
            target[-1] = self.command[-1]
        self.command = target
        self.goal = target.copy()

    def reap(self):
        for agent in self.retired[:]:
            if not agent.job or agent.job.done():
                agent.close()
                self.retired.remove(agent)

    def retire(self):
        if self.agent:
            self.retired.append(self.agent)
            self.agent = None
        self.reap()

    def close(self):
        self.retire()
        for agent in self.retired:
            agent.close()

    def tick(self, w, shot):
        self.reap()
        tick = shot.tick
        actual = w.read()
        entry = self.bus.poll()
        start = False
        message = None
        if entry:
            kind, content, received = entry
            self.response = round((time.monotonic_ns() - received) / 1e6, 1)
            if kind == "key" and content == "reset":
                return False
            if kind == "key" and content == "stop":
                self.retire()
                self.stopped = True
                self.freeze_motion(actual)
                self.phase = "operator_stop"
                self.marks.appendleft((tick, "stop", "已停止，重置后可重新操作"))
            elif not self.stopped:
                if kind in ("key", "jog"):
                    if self.agent:
                        self.retire()
                        self.freeze_motion(actual)
                    if kind == "jog":
                        if self.response > 120:
                            self.marks.appendleft((tick, "stale", content))
                        else:
                            delta = button(HOME, content) - HOME
                            delta[:3] /= 3
                            delta[3:6] /= 5
                            self.goal = np.clip(self.goal + delta, LO, HI)
                            self.marks.appendleft((tick, "jog", content))
                    else:
                        self.goal = button(self.goal, content)
                        self.marks.appendleft((tick, "manual", content))
                    self.phase = "manual"
                else:
                    if self.agent is None or self.agent.terminal:
                        self.retire()
                        self.agent = Controller(content, self.bus.model)
                        self.agent.latest.extend(self.window)
                        self.agent.target = self.command.copy()
                        start = True
                    else:
                        message = content
                    self.marks.appendleft((tick, "user", content))
        if self.agent and not self.agent.terminal:
            agent = self.agent
            n = len(agent.events)
            try:
                self.command, phase = agent.tick_once(
                    shot, actual, lambda: w.view("wrist"), start=start, message=message
                )
                self.epoch = agent.epoch
                self.phase = agent.terminal or ("thinking" if agent.job else phase)
                if agent.requests:
                    q = agent.requests[-1]
                    self.latency = round((q["end"] - q["sent"]) / 1e6, 1)
                for e in agent.events[n:]:
                    if e["kind"] in (
                        "dispatch",
                        "resume",
                        "stale",
                        "veto",
                        "interrupt",
                        "finish",
                        "wrist",
                    ):
                        self.marks.appendleft(
                            (
                                tick,
                                e["kind"],
                                e.get("pair")
                                or e.get("status")
                                or e.get("reason")
                                or e.get("message")
                                or (
                                    "confirmed" if e.get("confirmed") else "unconfirmed"
                                ),
                            )
                        )
                if agent.terminal in (
                    "interrupted_contact",
                    "tracking_stopped",
                    "held_stopped",
                    "budget",
                ):
                    self.stopped = True
            except (ValueError, RuntimeError, OSError, TimeoutError) as exc:
                self.marks.appendleft((tick, "error", type(exc).__name__))
                self.retire()
                self.stopped = True
                self.phase = "error"
                self.freeze_motion(actual)
        elif not self.agent:
            self.command = limit(self.command, self.goal)
        self.window.append(shot)
        return True

    def apply(self, world):
        sent, blocked, _ = self.output.step(
            self.bus, world, self.command, automated=self.agent is not None
        )
        if blocked:
            self.command, self.goal = sent, sent.copy()
            if self.agent:
                self.agent.target = sent.copy()
            self.marks.appendleft((world.clock - 1, "hold", "新输入先于下发，暂时保持"))

    def frame(self, w, shot, fps):
        enc = w.read()
        view = dict(
            seq=shot.tick,
            hz=round(fps, 1),
            model=self.bus.model,
            latency=self.latency,
            input_ms=self.response,
            epoch=self.epoch,
            phase=self.phase,
            stopped=self.stopped,
            pose=[round(x * 1000, 1) for x in enc[:3]]
            + [round(x, 1) for x in np.rad2deg(enc[3:6])],
            gap=round((enc[-1] - 0.006) * 2000, 1),
            events=list(self.marks),
            overhead=jpeg(shot.rgb),
            front=jpeg(w.view("front", False)),
            wrist=jpeg(w.view("wrist", False)),
            regions={k: r.record() for k, r in shot.regions.items()},
        )
        self.bus.frame = json.dumps(
            view, ensure_ascii=False, separators=(",", ":")
        ).encode()


def simulate(bus):
    while not bus.closed.is_set():
        session = Session(bus)
        try:
            with World(DEMO) as w:
                samples = deque(maxlen=30)
                deadline = time.monotonic()
                while not bus.closed.is_set():
                    now = time.monotonic()
                    samples.append(now)
                    fps = (
                        (len(samples) - 1) / (now - samples[0])
                        if now > samples[0]
                        else 0
                    )
                    shot = measure(w.clock, time.monotonic_ns(), w.view())
                    if not session.tick(w, shot):
                        break
                    session.frame(w, shot, fps)
                    session.apply(w)
                    deadline = max(deadline + 1 / HZ, time.monotonic())
                    bus.closed.wait(max(0, deadline - time.monotonic()))
        finally:
            session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=PROFILES)
    parser.add_argument(
        "--server", type=Path, help="Already running verified server.json"
    )
    parser.add_argument("--port", type=int, default=18748)
    args = parser.parse_args()
    if args.server and not args.model:
        parser.error("--server requires --model")
    bus = Bus(args.model)
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: bus.closed.set())
    with (
        ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server,
        service(args.model, args.server),
    ):
        server.bus = bus
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        print(
            f"Local simulation only: http://127.0.0.1:{server.server_port}/", flush=True
        )
        try:
            simulate(bus)
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    if "--workbench" in sys.argv[1:]:
        # Keep the original simulator API and port stable for existing users.
        import runpy

        sys.argv.remove("--workbench")
        path = ROOT / "scripts/rua_board/serve.py"
        sys.path.insert(0, str(path.parent))
        sys.modules["console"] = sys.modules[__name__]
        runpy.run_path(str(path), run_name="__main__")
    else:
        main()
