"""Independent calibration scenes for the active wrist measurement tool.

An analytic renderer supplies RGB only. Surface bounds and heights are used
after reconstruction to report bias, coverage and false foreground.
"""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic_ns

import cv2
import numpy as np

from rua_dojo.arm import Arm, TABLE, rz
from rua_runs import store
from rua_survey import views, stereo


@dataclass(frozen=True)
class Scene:
    xy: tuple
    dimensions: tuple
    yaw: float
    colour: tuple
    mode: str
    seed: int

    def local(self, points):
        return (points - [*self.xy, TABLE]) @ rz(self.yaw)

    def interior(self, points, shrink):
        xyz = self.local(points)
        dist = np.abs(xyz[..., :2]) - 0.5 * np.array(self.dimensions[:2])
        return np.max(dist, axis=-1) < -shrink


def origins():
    return [
        Arm(side, np.array([x, -0.45, TABLE]), np.pi / 2, np.zeros(6))
        for side, x in (("left", -0.3), ("right", 0.3))
    ]


def texture(seed):
    rng = np.random.default_rng(seed)
    return cv2.GaussianBlur(
        rng.normal(0, 1, (1024, 1024)).astype("float32"), (5, 5), 0.87
    )


def sample(xyz, field):
    return cv2.remap(
        field,
        (xyz[..., :2] * 1100 + 512).astype("float32"),
        None,
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REFLECT101,
    )


def render(cam, scene, field, seed):
    # Cast a ray through every pixel, with exact slab intersections for
    # a finite cuboid. No disparity or projections are copied into the image.
    yy, xx = np.indices((480, 640), dtype=np.float64)
    direction = (
        np.stack((xx - 320, yy - 240, np.full_like(xx, cam.focal)), axis=2)
        @ cam.basis.T
    )
    origin = scene.local(cam.eye)
    ray = direction @ rz(scene.yaw)
    dims = np.array(scene.dimensions)
    lo, hi = dims * [-0.5, -0.5, 0], dims * [0.5, 0.5, 1]
    with np.errstate(divide="ignore", invalid="ignore"):
        a, b = (lo - origin) / ray, (hi - origin) / ray
        ground = (TABLE - cam.eye[2]) / direction[:, :, 2]
    entrance = np.minimum(a, b)
    near = entrance.max(2)
    far = np.maximum(a, b).min(2)
    hit = (near < far) & (near > 0) & (near < ground)
    points = cam.eye + direction * np.where(hit, near, ground)[:, :, None]
    soil = (
        sample(points, field) * 42
        + np.sin(points[:, :, 1] * 205) * 6
        + np.sin(points[:, :, 0] * 66) * 3
    )
    brightness = np.take([0.74, 0.67, 1.0], entrance.argmax(2))
    background = soil[:, :, None] + [139, 93, 70]
    gain = {"plain": 0, "fine": 34, "grain": 4}[scene.mode]
    tex = sample(scene.local(points), field) * gain
    if scene.mode == "grain":
        tex += 18 * np.sin(scene.local(points)[:, :, 0] * 735)
    target = brightness[:, :, None] * (np.array(scene.colour) + tex[:, :, None])
    rgb = np.where(hit[:, :, None], target, background)
    raw = cv2.GaussianBlur(rgb.astype("float32"), (3, 3), 0.62)
    raw += np.random.default_rng(seed).normal(0, 1.4, raw.shape)
    return np.clip(np.rint(raw), 0, 255).astype("uint8"), hit


def describe(cloud, scene, pair):
    # Define expected pixels with rays and known surfaces, independently
    # of whether the estimator accepted them or where it put them.
    z = cloud.xyz[:, 2] - TABLE
    truth = scene.dimensions[2]
    vv, uu = np.indices((480, 640))
    rays = (
        np.stack(
            [
                uu - pair.principal[0],
                vv - pair.principal[1],
                np.full_like(uu, stereo.FOCAL),
            ],
            axis=2,
        )
        @ pair.basis.T
    )
    high = pair.reference + rays * (
        (TABLE + truth - pair.reference[2]) / rays[:, :, 2:]
    )
    target = scene.interior(high, 0.004)
    u, v = cloud.uv.T
    keep = target[v, u]
    low = pair.reference + rays[v, u] * ((TABLE - pair.reference[2]) / rays[v, u, 2:])
    edge = scene.interior(low, -0.015) | scene.interior(high[v, u], -0.015)
    region = np.linalg.norm(low[:, :2] - scene.xy, axis=1) < 0.145
    floor = (~edge) & region
    if not np.any(keep) or not np.any(floor):
        raise ValueError("No support for measurement")
    err = (z[keep] - truth) * 1000.0
    return dict(
        expected=int(target.sum()),
        top=int(keep.sum()),
        table=int(floor.sum()),
        supported=int((abs(err) <= 4).sum()),
        raised_table=int((z[floor] > 0.005).sum()),
        bias_mm=round(float(np.median(err)), 3),
        median_error_mm=round(float(np.median(np.abs(err))), 3),
        p90_error_mm=round(float(np.percentile(np.abs(err), 90)), 3),
        table_median_mm=round(float(np.median(np.abs(z[floor])) * 1000), 3),
    )


def cases():
    # Three aspect ratios and sizes, four orientations, two types of
    # material texture and unpatterned views, including achromatic faces.
    for i, (xy, angle) in enumerate(
        zip(
            [(-0.325, -0.19), (0.385, -0.036), (0.017, -0.115), (-0.16, 0.056)],
            [0.01, 0.67, -0.95, 1.37],
            strict=True,
        )
    ):
        for j, dims in enumerate(
            [(0.085, 0.019, 0.012), (0.069, 0.036, 0.033), (0.043, 0.045, 0.068)]
        ):
            for mode in ("fine", "grain", "plain"):
                yield Scene(
                    xy,
                    dims,
                    angle,
                    [(233, 232, 226), (58, 56, 55), (44, 163, 190)][j],
                    mode,
                    1273 + 127 * i + j,
                )


def capture(scene):
    field = texture(scene.seed)
    aim = scene.xy + np.array([0.007, -0.006])
    view = views.plan(origins(), aim)
    left, right = [views.predict(view.arm, q) for q in view.joints]
    a, b = [
        render(c, scene, field, scene.seed + i)[0]
        for i, c in enumerate((left, right), 1)
    ]
    return left, right, a, b, view.target


def evaluate(scene):
    inputs = capture(scene)
    started = monotonic_ns()
    cloud = stereo.measure(*inputs)
    elapsed = (monotonic_ns() - started) * 1e-6
    result = describe(
        cloud, scene, stereo.rectification(inputs[0], inputs[1], inputs[-1])
    )
    return dict(
        scene=vars(scene),
        rgb=[sha256(v.tobytes()).hexdigest() for v in inputs[2:4]],
        metrics=result,
        time_ms=round(elapsed, 3),
    )


def summarize(rows):
    data = [r["metrics"] for r in rows]

    def mid(k):
        return round(float(np.median([v[k] for v in data])), 3)

    return dict(
        n=len(rows),
        within_4mm=sum(v["median_error_mm"] <= 4.0 for v in data),
        median_of_medians_mm=mid("median_error_mm"),
        worst_median_mm=max(v["median_error_mm"] for v in data),
        median_p90_mm=mid("p90_error_mm"),
        table_mm=mid("table_median_mm"),
        floor_outliers=sum(v["raised_table"] for v in data),
        floor=sum(v["table"] for v in data),
        expected_on_top=sum(v["expected"] for v in data),
        accepted_on_top=sum(v["top"] for v in data),
        within_on_top=sum(v["supported"] for v in data),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    cv2.setNumThreads(1)
    rows = []
    for scene in cases():
        row = evaluate(scene)
        print(
            len(rows),
            scene.mode,
            scene.dimensions[2],
            row["metrics"]["top"],
            row["metrics"]["median_error_mm"],
            row["time_ms"],
            flush=True,
        )
        rows.append(row)
    files = [
        Path(__file__),
        *(
            Path(__file__).parent / "rua_survey" / name
            for name in ("views.py", "stereo.py")
        ),
    ]
    result = dict(
        sources={f.name: sha256(f.read_bytes()).hexdigest() for f in files},
        summary={
            mode: summarize([r for r in rows if r["scene"]["mode"] == mode])
            for mode in ("fine", "grain", "plain")
        },
        all=summarize(rows),
        rows=rows,
    )
    if a.verify:
        saved = json.loads(a.out.read_bytes())
        for k, r in enumerate(rows):
            assert 0 < saved["rows"][k]["time_ms"] <= 10000
            r["time_ms"] = saved["rows"][k]["time_ms"]
        assert json.loads(json.dumps(result, allow_nan=False)) == saved
    else:
        store(a.out, result)
    print(result["all"])


if __name__ == "__main__":
    main()
