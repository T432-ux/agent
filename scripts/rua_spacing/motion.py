"""Two picks to the same supporting surface. No simulator or task-specific predicates."""

from dataclasses import asdict, replace
from math import dist
from time import monotonic_ns

from catalog import bind, observe
from controller import HOLD
from perform import execute as plain
from placement import body, landed
from servo import MotionStop, Refusal

from .geometry import consistent, profile, reserve, refine, locate

MODES = ("center", "reserve", "watch")


def applicable(program, scene):
    if len(program) != 2 or any(len(q) != 3 or q[0] != "G" for q in program):
        return False
    a, b = program
    return (
        a[2] == b[2]
        and len(set(a[1:] + b[1:])) == 3
        and scene.items[a[2]].form == "plane"
        and all(
            scene.items[q[1]].form in ("pinch", "cap", "tab", "stem") for q in program
        )
    )


def capture(photo, state, reason):
    f, g = photo(reason), photo("survey")
    if f.step != g.step:
        raise Refusal("Asynchronous measurements")
    scene = observe(f, state())
    clouds = (f.points().reshape(-1, 3), g.points().reshape(-1, 3))
    return scene, clouds, f


def probe(clouds, source, table):
    a, b = [profile(x, source, table) for x in clouds]
    consistent(a, b)
    return a


def verify_sites(clouds, parts, level, sites):
    seen = []
    for part, target in zip(parts, sites, strict=True):
        a, b = [locate(c, target, level + part.height) for c in clouds]
        if dist(a, b) > 0.004:
            raise MotionStop("Different landing locations at the two resolutions")
        seen.append(a)
    return seen


def execute(mode, program, initial, state, photo, advance, rec):
    if mode not in MODES:
        raise ValueError("Unknown spacing option")
    suitable = applicable(program, initial)
    rec["shared"] = suitable
    if mode == "center" or not suitable:
        return plain(program, initial, state, photo, advance, rec)
    scene, clouds, _ = capture(photo, state, "preflight")
    rec["preflight"] = scene.dump()
    if abs(scene.table - initial.table) > 0.003:
        raise Refusal("The table moved")
    a = program[0]
    original = initial.items
    _, base = bind(scene, original[a[2]], radius=0.012)
    bodies = [bind(scene, original[c[1]], radius=0.012)[1] for c in program]
    parts = tuple(probe(clouds, s, scene.table) for s in bodies)
    plan = reserve(parts, base, clouds)
    rec["reservation"] = asdict(plan)
    rec["profiles"] = [asdict(x) for x in parts]
    sites = []
    observations = []
    for i, cmd in enumerate(program):
        k, src = bind(scene, bodies[i], radius=0.009)
        stage = dict(
            command=cmd,
            step=scene.step,
            source=k,
            marks=[],
            feedback={},
            method="separate",
        )
        rec["segments"].append(stage)
        if not i:
            xy = plan.sites[0]
        else:
            consistent(parts[i], probe(clouds, src, scene.table))
            xy = plan.sites[1]
            if mode == "watch":
                fresh = refine(plan, base, observations[0], clouds)
                stage["available"] = fresh
                xy = fresh["xy"]
        sites.append(xy)
        width = 2 * parts[i].radius
        landing = replace(base, xy=xy, length=width, width=width)
        stage["receiver"] = landing.dump()
        body(scene, state, advance, photo, src, landing, stage)
        after, clouds, image = capture(photo, state, "outcome")
        stage.update(observation=image.step, after=after.dump())
        if abs(after.table - scene.table) > 0.003:
            raise MotionStop("Changed table height")
        proof = landed(image, scene, src, landing)
        stage["evidence"] = proof
        if not proof["confirmed"]:
            raise MotionStop("Could not verify the local transfer")
        observations = verify_sites(clouds, parts[: i + 1], base.level, sites)
        stage.update(tops=observations, verified_at=monotonic_ns())
        scene = after
    for _ in range(6):
        advance(HOLD, "check")
    _, clouds, after = capture(photo, state, "outcome")
    again = verify_sites(clouds, parts, base.level, sites)
    motions = [dist(x, y) for x, y in zip(observations, again, strict=True)]
    separation = dist(*again)
    rec["final"] = dict(
        tops=again, step=after.step, motions=motions, separation=separation
    )
    if max(motions) > 0.004 or separation < sum(plan.radii) + 0.003:
        raise MotionStop("Could not verify two stable separated tops")
