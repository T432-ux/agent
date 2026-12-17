"""Simulated oblique RGB only. The measured pad supplies a geometric template."""

from datetime import datetime, timezone
from hashlib import sha256
from math import atan, degrees, pi, cos, sin
from pathlib import Path
from random import Random
import argparse
import json

from rua_slide.experiment import Trial, mj, np, cv2, manifest as slide_manifest
from rua_slide.fixture import cases, COLORS, SHAPES
from rua_moving.fixture import MORE
from rua_slide.geometry import Alignment, Uncertain, angle
from rua_slide.plan import model_based
from rua_slide.policy import path, stroke, limit, HOME
from rua_oblique.observe import observe, ORIGIN, AXES, F
from rua_runs import store, begin

ROOT = Path(__file__).resolve().parents[1]
PARK = [0.30, -0.212, 0.155, 0.0, 0.0, 0.0, 0.052]
HORIZON = 600


def layouts(split):
    if split == "dev":
        yield from cases("dev")
        return
    if split != "new":
        raise ValueError(split)
    rng = Random(23485901)
    for name in ["seat", "steps", "side", "upper", *MORE]:
        for k in range(6):
            theta = rng.uniform(-pi, pi)
            scale = rng.uniform(0.85, 1.23)
            yaw = (0, 23, -47, 86, -117, 157)[k] * pi / 180
            distance = rng.uniform(0.096, 0.129)
            a = rng.uniform(-0.57, 0.57) + pi * (k % 2)
            dx, dy = distance * cos(a), distance * sin(a)
            x, y = rng.uniform(-0.023, 0.023), rng.uniform(-0.029, 0.029)
            yield dict(
                name=f"new-{name}-{k}",
                shape=name,
                boxes=(np.array((SHAPES | MORE)[name]) * scale).tolist(),
                start=[x - dx, y - dy, theta],
                goal=[x + dx, y + dy, theta + yaw],
                height=rng.uniform(0.022, 0.036),
                colour=rng.choice(COLORS),
                density=rng.uniform(450, 870),
                friction=rng.uniform(0.64, 1.18),
                grip=rng.uniform(0.8, 1.56),
            )


def manifest(split):
    core = slide_manifest("dev")["version"]
    paths = [
        Path(__file__),
        *(ROOT / "scripts/rua_oblique").glob("*.py"),
        ROOT / "scripts/rua_moving/fixture.py",
        ROOT / "scripts/rua_dojo/vision.py",
        ROOT / "scripts/rua_dojo/arm.py",
    ]
    core["sources"].update(
        {
            str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
            for p in sorted(paths)
        }
    )
    core.update(
        max_steps=HORIZON,
        center_mm=7,
        yaw_deg=7,
        channel="RGB 640x480",
        acquisition="Record unparked view, move the gripper to the side and look. Only the latter may be used for contact. Reacquire after every stroke. No depth or object IDs in policy.",
    )
    return json.loads(
        json.dumps(dict(split=split, version=core, cases=list(layouts(split))))
    )


class Scene(Trial):
    def __init__(self, case):
        super().__init__(case)
        cam = self.model.camera("front")
        cam.pos[:] = ORIGIN
        cam.fovy[0] = degrees(2 * atan(240 / F))
        rotation = AXES @ np.diag([1.0, -1.0, -1.0])
        mj.mju_mat2Quat(cam.quat, rotation.ravel().copy())
        self.model.vis.global_.offheight = 480
        self.model.vis.global_.offwidth = 640
        mj.mj_forward(self.model, self.data)

    def colour(self):
        if self._renderer is None:
            self._renderer = mj.Renderer(self.model, height=480, width=640)
        self._renderer.update_scene(self.data, camera="front")
        return self._renderer.render().copy()


def execute(see, read, advance):
    q = read().copy()
    steps = 0
    exposures = []
    status = "budget"
    reason = ""

    def move(a, phase):
        nonlocal steps, q
        advance(a, phase)
        steps += 1
        q = a.copy()

    def travel(dest, phase):
        while not np.array_equal(q, dest):
            move(limit(q, dest), phase)
        for _ in range(3):
            move(q, phase)

    def sample(previous):
        rgb = see()
        row = dict(tick=steps, photo=sha256(rgb.tobytes()).hexdigest())
        exposures.append(row)
        try:
            f = observe(rgb, previous)
        except Uncertain as exc:
            row["error"] = str(exc)
            raise
        estimate = f.pose
        row.update(
            center=estimate.center.tolist(),
            flat=f.object.shape.center.tolist(),
            pad=f.pad.shape.center.tolist(),
            turn=float(angle(-estimate.yaw)),
            height=estimate.height,
            agreement=estimate.agreement,
            alternative=estimate.alternative,
            fit_ms=round(f.elapsed_ms, 4),
        )
        return f

    try:
        sample(None)
    except Uncertain:
        pass
    travel(PARK, "park")
    try:
        reference = None
        for j in range(6):
            result = sample(reference)
            if reference is None:
                reference = result
            p = result.pose
            e = Alignment(
                reference.pad.shape.center - p.center,
                float(angle(-p.yaw)),
                1 - p.agreement,
            )
            if e.close():
                status = "aligned"
                break
            if j == 5:
                break
            command, metrics = model_based(p.body(reference.pad.shape), e, p.height)
            actions = [(a, b) for a, b in path(q, command) if b != "look"]
            if steps + len(actions) + 76 > HORIZON:
                break
            exposures[-1].update(plan=stroke(command), estimate=metrics)
            for a, phase in actions:
                move(a, phase)
            travel(PARK, "park")
    except Uncertain as exc:
        status = "uncertain"
        reason = str(exc)
    travel(np.array(HOME), "home")
    for _ in range(6):
        move(q, "settle")
    if steps > HORIZON:
        raise RuntimeError("Exceeded the simulation step allowance")
    return dict(steps=steps, status=status, reason=reason, exposures=exposures)


def run(c):
    with Scene(c) as w:
        initial = dict(object=w.state(), hand=w.read().tolist())
        rows = []

        def act(q, phase):
            lo, hi = w.advance(q)
            rows.append(
                dict(
                    action=q.tolist(),
                    phase=phase,
                    hand=w.read().tolist(),
                    object=w.state(),
                    bottom=lo,
                    top=hi,
                )
            )

        result = execute(w.colour, w.read, act)
        return dict(initial=initial, rows=rows, result=result)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--split", choices=("dev", "new"))
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    cv2.setNumThreads(1)
    if a.register:
        store(
            a.out,
            dict(
                date=datetime.now(timezone.utc).isoformat(),
                batches={k: manifest(k) for k in ("dev", "new")},
            ),
        )
        return
    if not a.protocol or not a.split:
        ap.error("Need a registration and a group")
    m = json.loads(a.protocol.read_bytes())["batches"][a.split]
    if manifest(a.split) != m:
        raise ValueError("Source or study changed")
    start = begin(a.out, m, a.resume)
    for i, c in enumerate(m["cases"][start:], start):
        d = a.out / f"{i:03}"
        d.mkdir()
        r = run(c)
        if m != manifest(a.split):
            raise ValueError("Source changed")
        store(d / "record.json", r)
        print(
            i,
            c["name"],
            r["result"]["steps"],
            r["result"]["status"],
            r["result"]["reason"],
            flush=True,
        )


if __name__ == "__main__":
    main()
