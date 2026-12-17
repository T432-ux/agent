"""Compare two viewpoint proposals by independent triangle projection, offline only."""

from pathlib import Path
import argparse
from hashlib import sha256
import math
import random
from time import perf_counter_ns

from rua_dojo.protocol import ROOT, read, digest
from rua_runs import store
from verify_rua_stream import stats

if not __debug__:
    raise RuntimeError("Keep assertions enabled")

REPORT = ROOT / "docs/agent-rua/dojo/vantage"
SEED = 983447
SIDES = ("left", "right")
DRAWS = 120


def registration():
    paths = [
        "rua_x5_optical.py",
        "probe_rua_vantage.py",
        "rua_vantage/visibility.py",
        "rua_dojo/visibility.py",
        "rua_dojo/arm.py",
        "rua_dojo/vision.py",
        "rua_dojo/trajectory.py",
        "rua_dojo_follow/relay.py",
    ]
    assets = read(REPORT.parent / "range/assets.json")["files"]
    geometry = {
        k: v
        for k, v in assets.items()
        if k.startswith("Assets/Robots/x5/")
        and (k.endswith("/X5A.urdf") or "/meshes/" in k)
    }
    return dict(
        sources={
            k: sha256((ROOT / "scripts" / k).read_bytes()).hexdigest() for k in paths
        },
        geometry=digest(geometry),
        seed=SEED,
        each=DRAWS,
        start_hidden_at_least=0.10,
        required_visible=0.98,
    )


def draw(rng, sign):
    def part(near):
        x = sign * rng.uniform(0.025, 0.407) if near else rng.uniform(-0.39, 0.39)
        return dict(
            xy=[x, rng.uniform(-0.208, 0.120)],
            width=rng.uniform(0.027, 0.052),
            yaw=rng.uniform(-math.pi / 4, math.pi / 4),
        )

    return dict(source=part(False), support=part(True), base=rng.choice((0.0, 0.035)))


def generate(root):
    import numpy as np
    from rua_x5_optical import MeshArm, Footprint
    from rua_dojo.arm import Arm, Blocked, TABLE
    from rua_dojo.vision import Patch
    from rua_dojo.trajectory import plan
    from rua_dojo.visibility import reveal
    from rua_dojo_follow.relay import level
    from rua_vantage.visibility import expose

    assets = read(REPORT.parent / "range/assets.json")["files"]
    robot = MeshArm(root, assets)

    def patch(p):
        return Patch(
            **p, height=p["width"], hue=0, box=None, residual=0.0, pixels=0, color=None
        )

    def inspect(mode, arm, q, part, z, view, opening):
        start = perf_counter_ns()
        try:
            if mode == "centre":
                target, gap = reveal(arm, q, part, z)
            else:
                action = expose(arm, q, part, z)
                target, gap = action.joints, action.gap
        except Blocked as e:
            return dict(ms=(perf_counter_ns() - start) / 1e6, reason=str(e))
        elapsed = (perf_counter_ns() - start) / 1e6
        visible = view.visible(robot, arm, target, opening)
        return dict(
            ms=elapsed, goal=target.tolist(), margin=float(gap), visible=visible
        )

    rows = []
    for side, sign in zip(SIDES, (-1, 1), strict=True):
        rng = random.Random(SEED + (sign > 0))
        arm = Arm(side, np.array([sign * 0.30, -0.45, TABLE]), math.pi / 2, np.zeros(6))
        n = 0
        for j in range(50000):
            values = draw(rng, sign)
            src = patch(values["source"])
            part = patch(values["support"])
            z = TABLE + values["base"] + part.height
            if math.dist(src.xy, part.xy) < 0.115:
                continue
            try:
                route = plan([arm], src, part, z)
                if not level(route):
                    continue
                q = route.pick.at(arm, route.top)
            except Blocked:
                continue
            opening = route.clamp * 0.054 - 0.01
            view = Footprint(part, z)
            start = view.visible(robot, arm, q, opening)
            if 10 * start > 9 * view.area:
                continue
            names = ("centre", "bundle") if n % 2 == 0 else ("bundle", "centre")
            rows.append(
                dict(
                    side=side,
                    draw=j,
                    scene=values,
                    q=q.tolist(),
                    opening=opening,
                    area=view.area,
                    start=start,
                    **{
                        mode: inspect(mode, arm, q, part, z, view, opening)
                        for mode in names
                    },
                )
            )
            n += 1
            if n % 20 == 0:
                print(side, n, j, flush=True)
            if n == DRAWS:
                break
        if n != DRAWS:
            raise ValueError("Insufficient occluded poses")
    return rows


def clear(row, mode):
    return 100 * row[mode].get("visible", 0) >= 98 * row["area"]


def summarize(rows):
    result = dict(n=len(rows))
    for name in ("centre", "bundle"):
        proposals = [r for r in rows if "visible" in r[name]]
        result[name] = dict(
            found=len(proposals),
            clear=sum(clear(r, name) for r in rows),
            covered=sum(r[name]["visible"] for r in proposals),
            pixels=sum(r["area"] for r in rows),
            elapsed_ms=stats(r[name]["ms"] for r in rows),
            visibility_given_proposal=stats(
                r[name]["visible"] / r["area"] for r in proposals
            ),
        )
    result["gained"] = sum(not clear(r, "centre") and clear(r, "bundle") for r in rows)
    result["lost"] = sum(clear(r, "centre") and not clear(r, "bundle") for r in rows)
    assert (
        result["bundle"]["clear"] - result["centre"]["clear"]
        == result["gained"] - result["lost"]
    )
    return result


def evaluate(rows):
    assert len(rows) == len(SIDES) * DRAWS
    for i, side in enumerate(SIDES):
        rng = random.Random(SEED + i)
        cursor = 0
        for row in rows[i * DRAWS : (i + 1) * DRAWS]:
            assert row["side"] == side and cursor <= row["draw"] < 50000
            while cursor <= row["draw"]:
                scene = draw(rng, 2 * i - 1)
                cursor += 1
            assert (
                scene == row["scene"]
                and row["area"] > 0
                and 0 <= 10 * row["start"] <= 9 * row["area"]
            )
            assert 0 <= row["opening"] <= 0.044 and len(row["q"]) == 6
            for method in ("centre", "bundle"):
                m = row[method]
                assert 0 < m["ms"] < 1e5
                if "reason" in m:
                    assert set(m) == {"reason", "ms"} and m["reason"]
                else:
                    assert 0 <= m["visible"] <= row["area"] and len(m["goal"]) == 6
                    assert (
                        m["margin"] > 0
                        and max(
                            abs(a - b) for a, b in zip(row["q"], m["goal"], strict=True)
                        )
                        <= 0.870001
                    )
    return dict(
        overall=summarize(rows),
        **{s: summarize([r for r in rows if r["side"] == s]) for s in SIDES},
    )


def static(rows):
    return [
        {
            **r,
            **{
                k: {key: v for key, v in r[k].items() if key != "ms"}
                for k in ("centre", "bundle")
            },
        }
        for r in rows
    ]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=REPORT / "mesh.json")
    ap.add_argument("--root", type=Path)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    identity = registration()
    if args.root:
        new = generate(args.root)
        if args.write:
            store(
                args.output, dict(protocol=identity, items=new, results=evaluate(new))
            )
    elif args.write:
        ap.error("Need the independent local X5 asset tree")
    report = read(args.output)
    rows = report["items"]
    assert report["protocol"] == identity and report["results"] == evaluate(rows)
    if args.root:
        assert static(new) == static(rows)
    print(report["results"]["overall"])


if __name__ == "__main__":
    main()
