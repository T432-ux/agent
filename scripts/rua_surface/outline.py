"""Align a cube's projected outline to local, unoriented RGB gradients.

All metric inputs are calibrated camera geometry or prior camera measurements.
The object count, dimensions, textures and pose are unknown.
"""

import cv2
import numpy as np

from rua_dojo.arm import TABLE, Blocked, wrap
from rua_dojo.vision import AXES, CENTRE, CORNERS, EYE, F, Patch, project
from rua_parallax.optics import HEAD

# A segment is on the silhouette if exactly one adjacent face faces the eye.
SIGNS = CORNERS * 2 - [0, 0, 1]
START, END = np.where(np.triu((SIGNS[:, None] != SIGNS).sum(2) == 1))
FACES = (SIGNS[START] + SIGNS[END]) * 0.5
SAMPLES = np.linspace(0.11, 0.89, 6)


def image_fields(rgb):
    if rgb.shape != (480, 640, 3) or rgb.dtype != np.uint8:
        raise Blocked("Expected the calibrated head camera")
    smooth = cv2.GaussianBlur(rgb, (5, 5), 0.77)
    dx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, scale=0.25)
    dy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, scale=0.25)
    power = dx * dx + dy * dy
    channel = power.argmax(2, keepdims=True)
    x = np.take_along_axis(dx, channel, axis=2)[..., 0]
    y = np.take_along_axis(dy, channel, axis=2)[..., 0]
    m = x * x + y * y
    # Bound the influence of very bright contours. This is a 2D structure
    # tensor for the most informative channel, not a colour segmentation.
    factor = 1 / np.maximum(1, m + 18**2)
    return np.stack(
        (factor * x * x, 2 * factor * x * y, factor * y * y), axis=2
    ), smooth


def candidates(smooth, base):
    outline = cv2.Canny(smooth, 54, 111, L2gradient=True)
    boxes = []
    for contour in cv2.findContours(outline, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
        u, v, w, h = cv2.boundingRect(contour)
        if not 10 <= min(w, h) <= max(w, h) <= 76 or min(w, h) < 0.48 * max(w, h):
            continue
        if cv2.contourArea(cv2.convexHull(contour)) < w * h * 0.49:
            continue
        mid = np.array([u + (w - 1) * 0.5, v + (h - 1) * 0.5])
        if not 100 <= mid[1] <= 335:
            continue
        x, y, z = HEAD.plane(mid, base + 0.022)
        if abs(x) > 0.45 or abs(y) > 0.26:
            continue
        if any(
            np.linalg.norm(mid - b[:2]) < 2.2 and abs(w - b[2]) + abs(h - b[3]) < 5
            for b in boxes
        ):
            continue
        boxes.append(np.r_[mid, w, h])
        if len(boxes) > 28:
            raise Blocked("No sparse contour proposal")
    return boxes


def transform(poses, base):
    x, y, w, a = poses.T
    c, s = np.cos(a), np.sin(a)
    eye_x, eye_y = EYE[0] - x, EYE[1] - y
    local = np.column_stack(
        [eye_x * c + eye_y * s, -eye_x * s + eye_y * c, EYE[2] - base - 0.5 * w]
    )
    active = np.sum(local[:, None, :] * FACES > 0.5 * w[:, None, None], axis=2) == 1
    offset = CORNERS[None] * w[:, None, None]
    ux = offset[:, :, 0] * c[:, None] - offset[:, :, 1] * s[:, None]
    uy = offset[:, :, 0] * s[:, None] + offset[:, :, 1] * c[:, None]
    offset[:, :, 0] = ux
    offset[:, :, 1] = uy
    xyz = offset + np.column_stack([x, y, np.full_like(x, base)])[:, None, :]
    return project(xyz), active, offset, xyz


def initial(boxes, base):
    # An edge component may be only the top face. Try both the middle of
    # the full silhouette and the upper plane, including oblique views.
    centres = np.array(boxes)[:, :2]
    dims = np.array(boxes)[:, 2:]
    anchors = HEAD.plane(centres, base + 0.022)
    scale = ((anchors - EYE) @ AXES)[:, 2] / F
    theta = np.deg2rad([0.0, -19.0, 19.0, -39.0, 39.0])
    count = len(theta)
    w0 = np.sqrt(dims.prod(1)) * scale * 0.8
    v0 = np.column_stack([anchors[:, :2], w0])
    guesses = np.column_stack([v0.repeat(count, 0), np.tile(theta, len(boxes))])
    pix, *_ = transform(guesses, base)
    size = dims.repeat(count, 0)
    result = []
    for coeff in (0.5, 1.0):
        projection = pix if coeff == 0.5 else pix[:, 1::2]
        factor = np.median(size / np.ptp(projection, axis=1), axis=1)
        width = np.clip(guesses[:, 2] * factor, 0.021, 0.079)
        rays = HEAD.rays(centres.repeat(count, 0))
        xy = EYE + rays * (base + coeff * width - EYE[2])[:, None] / rays[:, 2:]
        result.append(np.column_stack([xy[:, :2], width, guesses[:, 3]]))
    return np.vstack(result)


def sample_at(field, where):
    shape = where.shape[:-1]
    # OpenCV limits output rows to 32766, independently of the input.
    pairs = where.reshape(len(where), -1, 2).astype(np.float32)
    return cv2.remap(field, pairs, None, cv2.INTER_LINEAR).reshape(*shape, 3)


def segments(poses, base):
    pix, active, offset, xyz = transform(poses, base)
    i, j = np.nonzero(active)
    start, end = START[j], END[j]
    diff = pix[i, end] - pix[i, start]
    length = np.maximum(np.linalg.norm(diff, axis=1), 1e-4)
    normal = np.stack([-diff[:, 1], diff[:, 0]], axis=1) / length[:, None]
    uv = pix[i, start, None, :] + diff[:, None, :] * SAMPLES[None, :, None]
    return i, start, end, normal, uv, length, offset, xyz


def scores(field, uv, normal, deltas):
    offsets = normal[:, None, :] * deltas[None, :, None]
    tensor = sample_at(field, uv[:, :, None, :] + offsets[:, None, :, :])
    x, y = normal.T
    return np.einsum("ijkc,ic->ijk", tensor, np.stack([x * x, x * y, y * y], 1))


def align(field, poses, base, span):
    i, start, end, normal, uv, length, offset, xyz = segments(poses, base)
    axis = np.arange(-span, span + 1, dtype=float)
    signal = scores(field, uv, normal, axis)
    prob = signal**3 * np.exp(-0.5 * (axis / (span * 0.66)) ** 2)
    mass = prob.sum(2)
    err = (prob @ axis) / (mass + 1e-5)
    # Inverse depth changes along the projected line. Interpolate in 3D.
    z = ((xyz - EYE) @ AXES)[:, :, 2]
    f = SAMPLES * z[i, start, None]
    t = (f / (f + (1 - SAMPLES) * z[i, end, None]))[:, :, None]
    at = (1 - t) * offset[i, start, None, :] + t * offset[i, end, None, :]
    depth = (1 - t) * z[i, start, None, None] + t * z[i, end, None, None]
    normal_3d = np.column_stack([normal, np.zeros(len(i))]) @ AXES.T
    forward = ((uv - CENTRE) / F * normal[:, None, :]).sum(2)
    row = (normal_3d[:, None, :] - forward[:, :, None] * AXES[:, 2]) * F / depth
    ds = np.sum(row * at, axis=2) / poses[i, 2, None]
    dr = (row[:, :, 1] * at[:, :, 0] - row[:, :, 0] * at[:, :, 1]) / poses[i, 2, None]
    jac = np.stack([row[:, :, 0], row[:, :, 1], ds, dr], axis=2) * 0.001
    w = length[:, None] * np.clip(mass, 0.0, 1.0)
    # Damped Gauss-Newton step with distance and rotation updated in mm.
    mats = np.zeros((len(poses), 4, 5))
    eq = np.concatenate([jac, err[:, :, None]], axis=2)
    np.add.at(mats, i, jac.transpose(0, 2, 1) @ (eq * w[:, :, None]))
    delta = np.linalg.solve(mats[:, :, :4] + 0.25 * np.eye(4), mats[:, :, 4:])[:, :, 0]
    delta[:, :3] *= 0.001
    delta[:, 3] *= 0.001 / poses[:, 2]
    poses += np.clip(
        delta, [-0.009, -0.009, -0.009, -0.19], [0.009, 0.009, 0.009, 0.19]
    )
    poses[:, 2] = np.clip(poses[:, 2], 0.018, 0.085)


def rate(field, poses, base):
    i, _, _, normal, uv, w, *_ = segments(poses, base)
    r = scores(field, uv, normal, np.array([-0.45, 0, 0.45]))
    s = r.max(2)

    def average(x):
        return np.bincount(i, w * x) / np.bincount(i, w)

    return average(s.mean(1)), average((s > 0.42).mean(1))


def fitting(rgb, base=TABLE):
    field, smooth = image_fields(rgb)
    boxes = candidates(smooth, base)
    if not boxes:
        return []
    poses = initial(boxes, base)
    for span in (4, 3, 2, 2, 1):
        align(field, poses, base, span)
    quality, share = rate(field, poses, base)
    result = []
    for j in np.argsort(-(quality + share * 0.36)):
        x, y, width, yaw = poses[j]
        if not (0.021 <= width <= 0.079 and abs(x) <= 0.45 and abs(y) <= 0.26):
            continue
        if any(
            np.linalg.norm(poses[j, :2] - p[:2]) < max(0.02, (width + p[2]) * 0.47)
            for p, *_ in result
        ):
            continue
        result.append((poses[j], quality[j], share[j]))
    return result


def patch(rgb, pose, base, quality):
    """Keep an appearance fingerprint in the interior of the projected top face."""
    x, y, side, theta = pose
    pix = transform(pose[None], base)[0][0]
    hull = cv2.convexHull(np.rint(pix[1::2]).astype(np.int32))
    if (hull < 1).any() or (hull[..., 0] >= 639).any() or (hull[..., 1] >= 479).any():
        raise Blocked("Unobservable face")
    left, top, w, h = cv2.boundingRect(hull)
    mask = np.zeros((h, w), np.uint8)
    cv2.fillConvexPoly(mask, hull - [left, top], 1)
    mask = (
        cv2.erode(
            mask,
            np.ones((3, 3), np.uint8),
            borderType=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
        > 0
    )
    if mask.sum() < 20:
        raise Blocked("No interior appearance measurement")
    pixels = rgb[top : top + h, left : left + w][mask]
    colour = tuple(map(int, np.median(pixels, axis=0)))
    hue = cv2.cvtColor(np.array([[colour]], np.uint8), cv2.COLOR_RGB2HSV)[0, 0, 0]
    box = cv2.boundingRect(np.rint(pix).astype(np.int32))
    return Patch(
        (float(x), float(y)),
        float(side),
        float(side),
        float(wrap(theta, np.pi / 2)),
        float(hue),
        box,
        float(1 - quality),
        len(pixels),
        colour,
    )


def detect(rgb):
    choices = []
    for pose, quality, share in fitting(rgb):
        if quality < 0.61 or share < 0.79:
            continue
        try:
            choices.append(patch(rgb, pose, TABLE, quality))
        except Blocked:
            continue
    if len(choices) > 12:
        raise Blocked("Too many competing measurements")
    return {chr(65 + i): p for i, p in enumerate(sorted(choices, key=lambda p: p.xy))}
