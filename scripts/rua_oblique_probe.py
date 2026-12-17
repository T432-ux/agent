"""Render independent planar cases into the same pinhole model as the head camera."""

from pathlib import Path
import sys
from math import atan, degrees
import argparse
import json

sys.path[:0] = [str(Path(__file__).resolve().parent / "rua_stream")]
import numpy as np  # noqa:E402
import cv2  # noqa:E402
import mujoco as mj  # noqa:E402
from rua_slide.fixture import Trial, cases  # noqa:E402
from rua_slide.geometry import angle, Uncertain  # noqa:E402
from rua_oblique.observe import observe, ORIGIN, F, AXES, masks, regions  # noqa:E402


def oblique(w):
    # As with the two parked arms, keep the idle test gripper beside the work area.
    for x in np.linspace(0.0, 0.30, 32):
        w.advance([x, -0.212, 0.155, 0.0, 0.0, 0.0, 0.052])
    cam = w.model.camera("front")
    cam.pos[:] = ORIGIN
    cam.fovy[0] = degrees(2 * atan(240 / F))
    transform = AXES @ np.diag([1.0, -1.0, -1.0])
    mj.mju_mat2Quat(cam.quat, transform.ravel().copy())
    w.model.vis.global_.offheight = 480
    w.model.vis.global_.offwidth = 640
    mj.mj_forward(w.model, w.data)
    with mj.Renderer(w.model, height=480, width=640) as renderer:
        renderer.update_scene(w.data, camera="front")
        return renderer.render().copy()


def evaluate(c, rgb):
    a, b, t = masks(rgb)
    result = dict(
        body=[p.box for p in regions(a, t)], pad=[p.box for p in regions(b, t)]
    )
    expected = np.array(c["start"])
    goal = np.array(c["goal"])
    try:
        r = observe(rgb)
        delta = r.pose.center - r.pad.shape.center
        result.update(
            at_mm=round(np.linalg.norm(expected[:2] - r.pose.center) * 1000, 3),
            goal_mm=round(np.linalg.norm(goal[:2] - r.pad.shape.center) * 1000, 3),
            delta_mm=round(np.linalg.norm(expected[:2] - goal[:2] - delta) * 1000, 3),
            yaw=round(degrees(abs(angle(expected[2] - goal[2] - r.pose.yaw))), 3),
            height_error=round((r.pose.height - c["height"]) * 1000, 3),
            iou=round(r.pose.agreement, 4),
            fit_ms=round(r.elapsed_ms, 3),
        )
    except Uncertain as exc:
        result.update(reason=str(exc))
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    cv2.setNumThreads(1)
    args.out.mkdir(exist_ok=False)
    for i, c in enumerate(cases("dev")):
        with Trial(c) as w:
            rgb = oblique(w)
        record = evaluate(c, rgb)
        print(
            i, {k: v for k, v in record.items() if k not in ("body", "pad")}, flush=True
        )
        assert cv2.imwrite(str(args.out / f"{i:02}.png"), rgb[:, :, ::-1])
        (args.out / f"{i:02}.json").write_text(json.dumps(record))
