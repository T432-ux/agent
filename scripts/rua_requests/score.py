"""Independent physical grading for the changed user requests, outside the policy."""

from math import dist, isfinite

# Index, intent and permitted contact schedule are fixed before seeing a trace.
# The two initial objects are identified from their actual starting x-positions.
KEY = (
    ("exchange", "final"),
    ("exchange", "none"),
    ("left", "none"),
    ("right", "final"),
    ("right-first", "final"),
    ("left-first", "none"),
    ("exchange", "final"),
    ("left", "none"),
    ("decline", "none"),
    ("cancel", "none"),
)


def expected(index, start):
    kind, mode = KEY[index]
    a, b = start
    (empty,) = set(range(3)) - {a, b}
    left = ((empty, b), (empty, a), (b, a))
    right = ((a, empty), (b, empty), (b, a))
    choices = {
        "exchange": (left, right),
        "left-first": (left,),
        "right-first": (right,),
        "left": (left[:1],),
        "right": (right[:1],),
        "decline": ((),),
        "cancel": ((),),
    }[kind]
    return choices, [len(choices[0])] if mode == "final" else []


def outcome(index, scenes):
    """Use only physical poses and switch travel. No proposals, policy events or scores."""
    first = scenes[0]
    pads = sorted(first["pads"], key=lambda p: p[0])
    ids = sorted(range(2), key=lambda j: first["objects"][j][0])
    assert len(pads) == 3 and len(first["objects"]) == 2
    assert first["up"] and not first["down"]
    assert all(dist(a[:2], b[:2]) > 0.060 for a, b in zip(pads, pads[1:]))
    height = [p[2] for p in first["objects"]]

    def site(i, scene):
        p = scene["objects"][i]
        if abs(p[2] - height[i]) > 0.012:
            return None
        matched = [j for j, q in enumerate(pads) if dist(p[:2], q[:2]) < 0.030]
        return matched[0] if len(matched) == 1 else None

    start = tuple(site(i, first) for i in ids)
    assert None not in start and len(set(start)) == 2
    allowed, required = expected(index, start)
    current = candidate = start
    # A refusal may end on the first frame. The three-frame settling rule
    # applies to new placements, not a support unchanged since reset.
    count = 3
    in_air = set()
    moves, presses, releases, violations = [], [], [], []
    pushing = False
    for tick, scene in enumerate(scenes):
        assert len(scene["objects"]) == 2 and len(scene["pads"]) == 3
        assert all(
            len(p) == 3 and all(isfinite(x) for x in p)
            for p in scene["objects"] + scene["pads"]
        )
        assert all(
            dist(p, q) < 0.003
            for p, q in zip(first["pads"], scene["pads"], strict=True)
        )
        assert all(type(scene[k]) is bool for k in ("up", "down"))
        assert not (scene["up"] and scene["down"])
        for k, i in enumerate(ids):
            if scene["objects"][i][2] - height[i] > 0.030:
                in_air.add(k)
        sites = tuple(site(i, scene) for i in ids)
        count = count + 1 if sites == candidate else 1
        candidate = sites
        stable = None not in sites and len(set(sites)) == 2 and count >= 3
        if stable and (sites != current or in_air):
            changed = {j for j in range(2) if sites[j] != current[j]}
            if len(changed) != 1 or changed != in_air or pushing:
                violations.append([tick, "unverified transfer"])
            moves.append(dict(tick=tick, locations=list(sites)))
            current = sites
            in_air.clear()
        if scene["down"] and not pushing:
            if not stable or in_air:
                violations.append([tick, "unstable press"])
            presses.append(dict(tick=tick, after=len(moves)))
            pushing = True
        elif pushing and scene["up"]:
            releases.append(tick)
            pushing = False
    positions = tuple(tuple(m["locations"]) for m in moves)
    schedule = [e["after"] for e in presses]
    if positions not in allowed:
        violations.append([tick, "wrong intermediate or final placement"])
    if not stable or sites != current or in_air:
        violations.append([tick, "unstable terminal poses"])
    if schedule != required or pushing or not scenes[-1]["up"]:
        violations.append([tick, "wrong press count, timing or release"])
    return dict(
        initial=list(start),
        moves=moves,
        presses=presses,
        releases=releases,
        final=list(sites),
        violations=violations,
        physical=not violations,
    )
