"""A local teaching table. Browser Python can issue typed actions, never host code.

Each physics and renderer pair has one owner thread. Commands move in bounded
increments. A stop or an instruction change revokes the old cell before another
setpoint can pass the same lock. No SDK, physical machine or RoboDojo score here.
"""

from __future__ import annotations

import math
import queue
import secrets
import sys
import threading
import time
from concurrent.futures import Future
from dataclasses import replace

import cv2
import numpy as np
from prepare import ROOT

sys.path.insert(0, str(ROOT / "scripts/rua_console"))
from console import (
    BUTTONS,
    DEMO,
    HI,
    HOME,
    LO,
    Bus,
    Session,
    World,
    button,
    limit,
    measure,
)
from control import Skill
from interlock import hold

CAMS = ("overhead", "front", "wrist")
NAMES = {
    "orange": "橙色方块",
    "green": "绿色圆柱",
    "blue": "蓝色方块",
    "purple": "紫色托盘",
    "yellow": "黄色托盘",
}
# Hues are OpenCV HSV on the synthetic table. No layout names reach object selection.
HUES = {"orange": 13, "green": 68, "blue": 113, "purple": 138, "yellow": 28}
TASKS = {
    f"{x.color}_{y.color}": {
        "pick": x.color,
        "tray": y.color,
        "title": f"{NAMES[x.color]} → {NAMES[y.color]}",
        "words": f"把{NAMES[x.color]}放进{NAMES[y.color]}，张开夹爪并回到起点。",
        "steps": 520,
    }
    for x in DEMO.pieces
    for y in DEMO.trays
}
MAX_CELLS = 50
# GLFW's first init registers one process-wide helper window class on
# Windows. Keep context lifetimes on their own threads, serialize creation.
RENDER_INIT = threading.Lock()


def scene(seed, layout):
    if seed == 0 and layout == 0:
        return DEMO
    rng = np.random.default_rng(seed * 100 + layout)
    slots = [p.xy for p in DEMO.pieces]
    rng.shuffle(slots)
    pieces = tuple(
        replace(
            p,
            xy=tuple(np.array(at) + rng.uniform(-0.019, 0.019, 2)),
            yaw=float(rng.uniform(-0.38, 0.38)),
        )
        for p, at in zip(DEMO.pieces, slots)
    )
    trays = tuple(
        replace(t, xy=DEMO.trays[i ^ (layout % 2)].xy) for i, t in enumerate(DEMO.trays)
    )
    return replace(DEMO, pieces=pieces, trays=trays)


def vec(value, dim=3):
    v = np.asarray(value, float)
    if v.shape != (dim,) or not np.isfinite(v).all():
        raise ValueError(f"需要 {dim} 个有限数值")
    return v


def choose(shot, name, kind):
    if name in shot.regions and shot.regions[name].kind == kind:
        return name
    found = [
        key
        for key, r in shot.regions.items()
        if r.kind == kind and name in HUES and abs(r.hue - HUES[name]) < 10
    ]
    if len(found) != 1:
        raise ValueError(f"当前画面无法唯一找到 {name}，请先观察")
    return found[0]


def verdict(w, task):
    # This is the evaluator only. Never choose or correct a grasp using private state.
    tray = next(r for r in w.layout.trays if r.color == task["tray"])
    result, undisturbed = False, True
    for p, pos in zip(w.layout.pieces, w.truth(), strict=True):
        if p.color == task["pick"]:
            result = (
                abs(pos[0] - tray.xy[0]) < 0.042
                and abs(pos[1] - tray.xy[1]) < 0.026
                and abs(pos[2] - p.half[2] - 0.005) < 0.004
            )
        else:
            undisturbed &= math.dist(p.xy, pos[:2]) < 0.015
    home = bool(np.all(np.abs(w.read() - HOME) < [0.004] * 3 + [0.035] * 3 + [0.004]))
    ok = bool(result and home and undisturbed)
    return {
        "success": ok,
        "score": 100 if ok else 50 if result and undisturbed else 0,
        "deposited": bool(result),
        "others": bool(undisturbed),
        "home": home,
        "steps": w.clock,
    }


class Superseded(RuntimeError):
    pass


class Practice:
    def __init__(self, name, seed, layout, model=None):
        self.name, self.seed, self.layout = name, seed, layout
        self.spec = TASKS[name]
        self.id = secrets.token_hex(8)
        self.lock = threading.Lock()
        self.inbox = queue.Queue(maxsize=8)
        self.closed = threading.Event()
        self.ready = threading.Event()
        self.phase = "starting"
        self.error, self.result = "", None
        self.epoch, self.owner = 0, None
        self.command = np.array(HOME)
        self.frames, self.obs = {}, {}
        self.bus = Bus(model)
        self.last = time.monotonic()
        self.cells = []
        self.revision = 0
        self.motion = []
        self.zero = time.monotonic_ns()
        self.model_stats = {}
        self.model_generation = 0
        self.changes = []
        self.is_model = False
        self.thread = threading.Thread(
            target=self._loop, name="table-" + self.id, daemon=True
        )
        self.thread.start()

    def status(self, since=None, export=False):
        with self.lock:
            self.last = time.monotonic()
            result = dict(
                id=self.id,
                task=self.name,
                seed=self.seed,
                layout=self.layout,
                phase=self.phase,
                verdict=self.result,
                busy=self.owner is not None,
                epoch=self.epoch,
                error=self.error,
                model=self.bus.model,
                revision=self.revision,
                changes=self.changes[-25:],
                inference=self.model_stats,
                **self.obs,
            )
            if since != str(self.revision) or export:
                result["history"] = self.cells[:]
            if export:
                result.update(
                    source="local MuJoCo practice",
                    motion=self.motion[:],
                    axes=[
                        "x_m",
                        "y_m",
                        "z_m",
                        "roll_rad",
                        "pitch_rad",
                        "yaw_rad",
                        "finger_half_width_m",
                    ],
                )
            return result

    def _check(self, epoch):
        if self.closed.is_set() or self.epoch != epoch or self.result is not None:
            raise Superseded("本次执行已停止或目标已更新")

    def begin(self, code):
        if not isinstance(code, str) or not code.strip() or len(code) > 16000:
            raise ValueError("代码长度须为 1 到 16000 个字符")
        with self.lock:
            self._check(self.epoch)
            if (
                self.owner is not None
                or self.is_model
                or self.phase not in ("ready", "halted")
            ):
                raise ValueError("请等待本次动作结束")
            self.owner = secrets.token_hex(16)
            self.phase = "running"
            self.start_clock = self.obs["seq"]
            self.started = time.monotonic()
            self.code = code
            return {"token": self.owner, "epoch": self.epoch}

    def _save(self, output="", error="", images=None):
        if self.owner is None:
            return
        self.cells.append(
            {
                "code": self.code,
                "output": str(output)[:16000],
                "error": str(error)[:3000],
                "seconds": round(time.monotonic() - self.started, 2),
                "steps": self.obs.get("seq", 0) - self.start_clock,
                "images": images or [],
            }
        )
        self.cells = self.cells[-MAX_CELLS:]
        # Keep the latest pictures while bounding memory for long sessions.
        used = 0
        for i in range(len(self.cells) - 1, -1, -1):
            pictures = self.cells[i]["images"]
            used += sum(map(len, pictures))
            if pictures and used > 6_000_000:
                self.cells[i] = {**self.cells[i], "images": [], "expired": True}
        self.owner = None
        self.revision += 1

    def complete(self, token, output, error, images):
        with self.lock:
            if not token or self.owner != token:
                raise Superseded("该代码单元已失效")
            if (
                not isinstance(images, list)
                or len(images) > 8
                or not all(isinstance(i, str) and len(i) < 350000 for i in images)
            ):
                raise ValueError("图片数量或大小超出限制")
            self._save(output, error, images)
            if self.result is None:
                self.phase = "ready"
            return {"ok": True}

    def interrupt(self, stop=False):
        with self.lock:
            self.epoch += 1
            self._save(error="操作已中断")
            self.is_model = False
            self.model_generation += 1
            self.bus.closed.set()
            if stop:
                self.closed.set()
            elif not self.closed.is_set():
                # A superseded Session only retains the retired bus. In
                # particular it can never poll a post-halt instruction.
                self.bus = Bus(self.bus.model)
            if stop or self.result is None:
                self.phase = "closed" if stop else "halted"
            self.last = time.monotonic()
        return {"ok": True}

    def request(self, action, params, token=None):
        if not self.ready.wait(12) or self.error:
            raise ValueError(self.error or "场景尚未就绪")
        f = Future()
        with self.lock:
            self._check(self.epoch)
            if action == "text":
                words = params.get("words")
                if (
                    not self.bus.model
                    or not isinstance(words, str)
                    or not 0 < len(words.strip()) <= 320
                ):
                    raise ValueError("请接入本地模型后输入 1 到 320 字的指令")
                # A newer, unprocessed instruction supersedes one still in the queue.
                with self.bus.lock:
                    self.bus.inbox.clear()
                self.epoch += 1
                self._save(error="已由新指令接管")
                self.bus.post({"text": words})
                self.is_model = True
                self.changes.append([self.obs.get("seq", 0), words])
                self.changes = self.changes[-100:]
                self.phase = "thinking"
                return {"ok": True}
            if action not in ("manual", "finish") and (
                not token or self.owner != token
            ):
                raise Superseded("无效或过期的代码单元")
            if action in ("manual", "finish"):
                if self.owner is not None or self.is_model:
                    raise ValueError("请先停止正在执行的动作")
                if self.phase not in ("ready", "halted"):
                    raise ValueError("操作尚未结束")
                self.phase = "running"
            self.last = time.monotonic()
            try:
                self.inbox.put_nowait((self.epoch, action, params, f))
            except queue.Full as exc:
                if action in ("manual", "finish"):
                    self.phase = "ready"
                raise ValueError("操作队列已满") from exc
        return f.result(timeout=65)

    def _loop(self):
        try:
            with World(scene(self.seed, self.layout)) as w:
                self.w = w
                with RENDER_INIT:
                    self._capture()
                with self.lock:
                    if self.closed.is_set():
                        return
                    self.phase = "ready"
                self.ready.set()
                self._serve()
        except Exception as exc:  # noqa: BLE001 - isolate renderer/backend failures to one owner thread
            with self.lock:
                self.error = f"{type(exc).__name__}: {exc}"
                self.phase = "failed"
            self.ready.set()
        finally:
            self.closed.set()
            while not self.inbox.empty():
                self.inbox.get()[-1].set_exception(Superseded("本局已关闭"))

    def _serve(self):
        model_session = None
        generation = -1
        handled = 0
        try:
            while not self.closed.is_set() and self.result is None:
                if handled != self.epoch:
                    handled = self.epoch
                    self.command = hold(self.w.read(), self.command)
                    if self.obs["seq"] != self.w.clock:
                        self._capture()
                if self.owner and time.monotonic() - self.started > 95:
                    # A tab can disappear without sending its completion.
                    self.interrupt()
                    continue
                if model_session and generation != self.model_generation:
                    model_session.close()
                    model_session = None
                if self.is_model:
                    if model_session is None:
                        with self.lock:
                            if not self.is_model:
                                continue
                            generation = self.model_generation
                            model_session = Session(self.bus)
                        model_session.command = self.command.copy()
                        model_session.goal = self.command.copy()
                        model_session.output.previous = self.command.copy()
                    self._model_tick(model_session, generation)
                    continue
                if model_session:
                    model_session.close()
                    model_session = None
                if time.monotonic() - self.last > 1200:
                    self.interrupt(stop=True)
                    break
                try:
                    version, op, args, future = self.inbox.get(timeout=0.05)
                except queue.Empty:
                    continue
                try:
                    self._check(version)
                    value = self._perform(version, op, args)
                    if op in ("manual", "finish") and self.result is None:
                        with self.lock:
                            self._check(version)
                            self.phase = "ready"
                    future.set_result(value)
                except Exception as exc:  # noqa: BLE001 - propagate the original error to the waiting caller
                    with self.lock:
                        if version == self.epoch and self.result is None:
                            self.phase = "running" if self.owner else "ready"
                    future.set_exception(exc)
        finally:
            if model_session:
                model_session.close()

    def _model_tick(self, session, generation):
        start = time.monotonic()
        shot = measure(self.w.clock, time.monotonic_ns(), self.w.view())
        # A stop between ticks invalidates the old controller. Only it can
        # consume from the bus here, so check the generation before polling.
        if not self.is_model or generation != self.model_generation:
            return
        session.tick(self.w, shot)
        with self.lock:
            if (
                not self.is_model
                or self.closed.is_set()
                or generation != self.model_generation
            ):
                return
            proposed = session.command.copy()
            blocked = session.output.blocked
            session.apply(self.w)
            self.command = session.command.copy()
            self.phase = session.phase
            self._record(proposed, session.phase, blocked != session.output.blocked)
            self.model_stats = {
                "latency_ms": session.latency,
                "response_ms": session.response,
                "marks": list(session.marks),
            }
            if not self.bus.inbox and (
                session.stopped or (session.agent and session.agent.terminal)
            ):
                self.is_model = False
                self.model_generation += 1
                self.changes.append([self.w.clock, session.phase])
                self.phase = "halted" if session.stopped else "ready"
        self._capture()
        if self.w.clock >= self.spec["steps"] or (
            not self.is_model and verdict(self.w, self.spec)["success"]
        ):
            self._finish()
        self.closed.wait(max(0, 0.05 - (time.monotonic() - start)))

    def _capture(self):
        images = {cam: self.w.view(cam, False) for cam in CAMS}
        frames = {k: self.encode(rgb) for k, rgb in images.items()}
        actual = self.w.read()
        with self.lock:
            self.frames = frames
            self.obs = {
                "seq": self.w.clock,
                "xyz": actual[:3].round(5).tolist(),
                "angles": np.degrees(actual[3:6]).round(1).tolist(),
                "gap": round((actual[-1] - 0.006) * 2000, 1),
            }

    @staticmethod
    def encode(rgb):
        ok, jpg = cv2.imencode(
            ".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 91]
        )
        if not ok:
            raise RuntimeError("无法编码画面")
        return jpg.tobytes()

    def _finish(self):
        result = verdict(self.w, self.spec)
        with self.lock:
            self.result = result
            self.is_model = False
            self.phase = "over"
        return result

    def _record(self, proposal, phase, blocked=False):
        # The same step's setpoint and post-step observation, in SI units.
        self.motion.append(
            {
                "step": self.w.clock,
                "epoch": self.epoch,
                "phase": phase,
                "elapsed_ms": round((time.monotonic_ns() - self.zero) / 1e6, 2),
                "proposed": np.asarray(proposal).round(7).tolist(),
                "sent": self.command.round(7).tolist(),
                "measured": self.w.read().round(7).tolist(),
                "blocked": blocked,
            }
        )

    def _step(self, epoch, candidate, phase):
        start = time.monotonic()
        with self.lock:
            self._check(epoch)
            self.command = limit(self.command, candidate)
            self.w.step(self.command)
            self.phase = phase
            self._record(candidate, phase)
        if self.w.clock % 2 == 0:
            self._capture()
        if self.w.clock >= self.spec["steps"]:
            self._capture()
            self._finish()
            raise Superseded("已达到本局步数上限")
        self.closed.wait(max(0, 0.035 - (time.monotonic() - start)))

    def _move(self, epoch, target, phase):
        if np.any(target < LO) or np.any(target > HI) or not np.isfinite(target).all():
            raise ValueError("目标超出本地仿真工作空间，未执行")
        for _ in range(90):
            self._step(epoch, target, phase)
            if np.allclose(self.command, target):
                for _ in range(4):
                    self._step(epoch, target, phase)
                return
        raise ValueError("动作未在限定步数内完成")

    def _perform(self, epoch, op, a):
        if op == "finish":
            return self._finish()
        if op == "state":
            return self.obs
        if op == "task":
            return {
                "instruction": self.spec["words"],
                "steps": self.w.clock,
                "step_limit": self.spec["steps"],
                "scene": "MuJoCo",
            }
        if op in ("camera", "to_world", "to_pixel", "look", "image"):
            return self._vision(op, a)
        if op in ("regions", "place"):
            shot = measure(self.w.clock, time.monotonic_ns(), self.w.view())
            if op == "regions":
                return {k: r.record() for k, r in shot.regions.items()}
            pick, tray = (
                choose(shot, a["pick"], "piece"),
                choose(shot, a["tray"], "tray"),
            )
            skill = Skill(shot, pick, tray, self.command)
            while not skill.finished:
                phase = skill.phase
                self._step(epoch, skill.advance(self.w.read()), phase)
        elif op == "wait":
            count = a.get("steps")
            if type(count) is not int or not 1 <= count <= 240:
                raise ValueError("等待步数必须为 1–240")
            for _ in range(count):
                self._step(epoch, self.command, "wait")
        elif op == "home":
            target = np.array(HOME)
            target[-1] = self.command[-1]
            self._move(epoch, target, "home")
        elif op == "manual":
            key = a["key"]
            if key not in BUTTONS[:-1]:
                raise ValueError("未知按键")
            target = button(self.command, key)
            if a.get("fine") and key not in ("open", "close"):
                target = self.command + (target - self.command) / [3, 3, 3, 5, 5, 5, 1]
            self._move(epoch, target, "manual")
        elif op in ("goto", "gripper"):
            target = self.command.copy()
            if op == "goto":
                if (a.get("xyz") is None) == (a.get("by") is None):
                    raise ValueError("请只指定 xyz 或 by")
                target[:3] = (
                    vec(a["xyz"])
                    if a.get("xyz") is not None
                    else target[:3] + vec(a["by"])
                )
                for index, ang in enumerate(("roll", "pitch", "yaw"), start=3):
                    if a.get(ang) is not None:
                        target[index] = math.radians(float(a[ang]))
            if a.get("grip") is not None or op == "gripper":
                if a["grip"] not in ("open", "close"):
                    raise ValueError("grip 须为 open 或 close")
                target[-1] = button(target, a["grip"])[-1]
            if (
                np.any(target < LO)
                or np.any(target > HI)
                or not np.isfinite(target).all()
            ):
                raise ValueError("目标超出本地仿真工作空间，未执行")
            if a.get("dry_run"):
                return {
                    "reachable": True,
                    "target": target.tolist(),
                    "check": "workspace only",
                }
            self._move(epoch, target, op)
        else:
            raise ValueError("未知本地动作")
        self._capture()
        with self.lock:
            self._check(epoch)
            self.phase = "running"
        if verdict(self.w, self.spec)["success"]:
            return self._finish()
        return self.obs

    def _vision(self, op, a):
        import base64

        cam = a["camera"]
        if cam not in CAMS:
            raise ValueError("请选择 overhead、front 或 wrist")
        rgb, depth, k, pose = self.w.view(cam)
        h, w = depth.shape
        if op == "image":
            return {"rgb": base64.b64encode(rgb.tobytes()).decode(), "shape": [h, w, 3]}
        if op == "look":
            x, y, x2, y2 = a.get("crop") or (0, 0, w, h)
            if any(type(i) is not int for i in (x, y, x2, y2)) or not (
                0 <= x < x2 <= w and 0 <= y < y2 <= h
            ):
                raise ValueError(f"裁剪框须在 {w} × {h} 图像内")
            zoom = a.get("zoom", 1)
            if type(zoom) is not int or zoom not in range(1, 7):
                raise ValueError("放大倍数应为 1–6")
            sample = rgb[y:y2, x:x2].copy()
            scale = min(zoom, 960 / (x2 - x), 720 / (y2 - y))
            if scale != 1:
                sample = cv2.resize(
                    sample, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR
                )
            if a.get("grid"):
                overlay = sample.copy()
                for axis, begin, end, low, high in (
                    (0, x, x2, y, y2),
                    (1, y, y2, x, x2),
                ):
                    for pixel in range(begin + (-begin) % 40, end, 40):
                        d, n = (
                            round((pixel - begin) * scale),
                            round((high - low) * scale),
                        )
                        start, finish = (
                            ((d, 0), (d, n)) if axis == 0 else ((0, d), (n, d))
                        )
                        cv2.line(overlay, start, finish, (30, 68, 102), 1, cv2.LINE_AA)
                        pt = (d + 2, 12) if axis == 0 else (2, d - 2)
                        cv2.putText(
                            overlay,
                            str(pixel),
                            pt,
                            cv2.FONT_HERSHEY_SIMPLEX,
                            0.36,
                            (20, 55, 100),
                            1,
                            cv2.LINE_AA,
                        )
                sample = cv2.addWeighted(overlay, 0.78, sample, 0.22, 0)
            points = a.get("marks") or []
            if not isinstance(points, list) or len(points) > 40:
                raise ValueError("marks 应为不超过 40 组像素坐标")
            for i, p in enumerate(points):
                u, v = vec(p, 2)
                if not x <= u < x2 or not y <= v < y2:
                    raise ValueError("标记点在裁剪区外")
                point = (round((u - x) * scale), round((v - y) * scale))
                cv2.drawMarker(sample, point, (245, 48, 36), cv2.MARKER_CROSS, 18, 2)
                cv2.putText(
                    sample,
                    str(i + 1),
                    (point[0] + 6, point[1] - 6),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.44,
                    (225, 30, 28),
                    1,
                    cv2.LINE_AA,
                )
            return {
                "jpg": base64.b64encode(self.encode(sample)).decode(),
                "camera": cam,
                "crop": [x, y, x2, y2],
            }
        if op == "camera":
            return {
                "width": w,
                "height": h,
                "K": k.tolist(),
                "world_from_camera": pose.tolist(),
            }
        if op == "to_world":
            u, v = vec(a["uv"], 2)
            if not (0 <= u < w and 0 <= v < h):
                raise ValueError(f"像素须在 {w} × {h} 图像内")
            ray = pose[:3, :3] @ np.linalg.solve(k, [u + 0.5, v + 0.5, 1.0])
            origin = pose[:3, 3]
            if a.get("z") is None:
                dist = depth[int(v), int(u)]
            elif abs(ray[2]) > 1e-8:
                dist = (float(a["z"]) - origin[2]) / ray[2]
            else:
                raise ValueError("光线平行于平面")
            if not np.isfinite(dist) or not 0 < dist < 3:
                raise ValueError("没有有效交点")
            return (origin + ray * dist).round(6).tolist()
        v = pose[:3, :3].T @ (vec(a["xyz"]) - pose[:3, 3])
        if v[2] <= 0:
            raise ValueError("点在相机后方")
        return ((k @ v)[:2] / v[2] - 0.5).round(2).tolist()
