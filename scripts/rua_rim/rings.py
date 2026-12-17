"""Open vessels from horizontal circular ridges in one calibrated image.

There is deliberately no access to instance masks, names, task IDs, object
models, stored poses, or an environment in this module.
"""

from dataclasses import asdict, dataclass
import cv2
import numpy as np

from sensing import support


@dataclass(frozen=True)
class Rim:
    xy: tuple
    radius: float
    top: float
    basin: float
    coverage: int
    scatter: float
    pixel: tuple
    slope: tuple = (0.0, 0.0)

    def dump(self):
        return asdict(self)


def project(frame, xyz):
    cam = (np.asarray(xyz) - frame.T[:3, 3]) @ frame.T[:3, :3]
    if np.any(cam[..., 2] <= 0):
        raise ValueError("Point behind the calibrated camera")
    p = cam @ frame.K.T
    return p[..., :2] / p[..., 2:]


def circles(points, rand, *, count=180):
    if len(points) < 28:
        return
    xyz = np.asarray(points, dtype=float)
    p = xyz[:, :2]
    if len(p) > 1400:
        p = p[rand.choice(len(p), size=1400, replace=False)]
    a, b, c = p[rand.integers(len(p), size=(3, count))]
    u = b - a
    v = c - a
    d = 2 * (u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])
    good = np.abs(d) > 0.0009
    x = (u * u).sum(axis=1)
    y = (v * v).sum(axis=1)
    centers = (
        a[good]
        + (x[:, None] * v - y[:, None] * u)[good, ::-1] * [1.0, -1.0] / d[good, None]
    )
    radii = np.linalg.norm(centers - a[good], axis=1)
    ok = (radii > 0.025) & (radii < 0.104)
    if not np.any(ok):
        return
    centers, radii = centers[ok], radii[ok]
    residual = (
        np.hypot(centers[:, 0, None] - p[:, 0], centers[:, 1, None] - p[:, 1])
        - radii[:, None]
    )
    scores = (np.abs(residual) < 0.0025).sum(axis=1)
    used = []
    for i in np.argsort(-scores):
        if scores[i] < 20 or len(used) >= 14:
            break
        center, r = centers[i], radii[i]
        if any(np.linalg.norm(center - z) < 0.010 for z in used):
            continue
        used.append(center)
        for tol in (0.0035, 0.0028):
            vec = xyz[:, :2] - center
            take = np.abs(np.linalg.norm(vec, axis=1) - r) < tol
            seg = xyz[take, :2]
            if len(seg) < 26:
                break
            cx, cy, k = np.linalg.lstsq(
                np.column_stack([2 * seg, np.ones(len(seg))]),
                (seg * seg).sum(axis=1),
                rcond=None,
            )[0]
            center = np.array([cx, cy])
            r = np.sqrt(max(0, k + cx**2 + cy**2))
        else:
            if not 0.025 < r < 0.104:
                continue
            arc = seg - center
            angles = np.arctan2(arc[:, 1], arc[:, 0])
            coverage = int(
                np.count_nonzero(np.histogram(angles, 36, (-np.pi, np.pi))[0])
            )
            if coverage < 17:
                continue
            scatter = float(np.median(abs(np.linalg.norm(arc, axis=1) - r)))
            yield center, float(r), float(np.median(xyz[take, 2])), coverage, scatter


def ridges(xyz, table):
    x, y, z = xyz.transpose(2, 0, 1)
    z = np.ascontiguousarray(z - table, dtype=np.float32)
    keep = (np.maximum(abs(x), abs(y)) < 0.46) & (z > 0.008) & (z < 0.36)
    kernel = np.ones((5, 3), np.uint8)
    ridge = (z >= cv2.dilate(z, kernel) - 0.0001) & (z > cv2.erode(z, kernel) + 0.0015)
    return xyz[ridge & keep]


def detect(frame):
    xyz = frame.points()
    table = support(xyz)
    points = ridges(xyz, table)
    rng = np.random.default_rng(491)
    levels = (points[:, 2] - table) * 1000
    hist = np.bincount(np.rint(levels).astype(int), minlength=370)
    peaks = np.convolve(hist, [1, 1, 1], mode="same")
    examined = []
    result = []
    cloud = xyz[::4, ::4].reshape(-1, 3)

    def add(center, r, height, arc, scatter, slope=(0.0, 0.0)):
        basin = cloud[(np.abs(cloud[:, :2] - center).max(axis=1) < r * 0.33), 2]
        if len(basin) < 8:
            return
        deep = float(np.median(basin))
        if deep < table - 0.004 or not 0.004 < height - deep < 0.13:
            return
        xy = tuple(float(f) for f in center)
        pixel = tuple(int(round(f)) for f in project(frame, (*xy, height)))
        if not (
            0 <= pixel[0] < frame.rgb.shape[1] and 0 <= pixel[1] < frame.rgb.shape[0]
        ):
            return
        result.append(Rim(xy, r, height, deep, arc, scatter, pixel, slope))

    for i in np.argsort(-peaks):
        if peaks[i] < 30:
            break
        if any(abs(i - j) < 5 for j in examined):
            continue
        examined.append(i)
        same = points[np.abs(levels - i) < 2.8]
        for center, r, height, arc, scatter in circles(same, rng):
            add(center, r, height, arc, scatter)
    # When resting on a smaller support a vessel can tilt. Require both a
    # coherent projected arc and a measured plane, without inventing the
    # opposite side of a clipped rim.
    unused = points
    for obj in result:
        unused = unused[
            np.linalg.norm(unused[:, :2] - obj.xy, axis=1) > obj.radius + 0.005
        ]
    for z0 in range(8, 352, 20):
        subset = unused[
            (unused[:, 2] > table + z0 * 0.001)
            & (unused[:, 2] < table + (z0 + 60) * 0.001)
        ]
        if len(subset) < 48 or np.ptp(subset[:, 2]) < 0.008:
            continue
        for center, r, mid, arc, scatter in circles(subset, rng, count=260):
            near = subset[
                np.abs(np.linalg.norm(subset[:, :2] - center, axis=1) - r) < 0.0025
            ]
            m = np.column_stack([near[:, :2] - center, np.ones(len(near))])
            y = near[:, 2]
            beta = np.linalg.lstsq(m, y, rcond=None)[0]
            if (
                not 0.05 < np.linalg.norm(beta[:2]) < 0.42
                or np.quantile(np.abs(m @ beta - y), 0.85) > 0.002
            ):
                continue
            add(
                center,
                r,
                float(beta[-1]),
                arc,
                scatter,
                tuple(float(k) for k in beta[:2]),
            )
    final = []
    for item in sorted(result, key=lambda k: (-k.coverage, k.scatter)):
        if not any(
            np.linalg.norm(np.subtract(t.xy, item.xy)) < min(t.radius, item.radius)
            for t in final
        ):
            final.append(item)
    return table, {
        chr(65 + i): s for i, s in enumerate(sorted(final, key=lambda t: t.pixel)[:12])
    }
