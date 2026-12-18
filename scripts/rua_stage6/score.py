"""Independent operator grading from end-of-step geometry, never the policy's claims."""

from math import dist, isfinite


# Objects are named by their starting order in robot coordinates. An 'either'
# exchange may use either intermediate sequence. A two-letter path must stop
# after two transfers even when a full swap would improve the native score.
KNOWN = (
    ("R", "end"),
    ("LRL", "off"),
    ("RLR", "end"),
    ("either", "off"),
    ("L", "off"),
    ("either", "end"),
    ("either", "end"),
    ("LR", "off"),
    ("RL", "end"),
    ("reject", "off"),
)
FRESH = (
    ("either", "each"),
    ("L", "end"),
    ("R", "off"),
    ("LRL", "off"),
    ("RLR", "end"),
    ("LR", "off"),
    ("RL", "end"),
    ("either", "each"),
    ("either", "each"),
    ("reject", "off"),
    ("reject", "off"),
)
INTERRUPT = (
    ("cancel", "off"),
    ("L", "off"),
    ("R", "end"),
    ("either", "end"),
    ("cancel", "off"),
    ("either", "off"),
)
SUITES = {"known": KNOWN, "fresh": FRESH, "interrupt": INTERRUPT}


def expected(key, start):
    route, frequency = key
    if route in ("reject", "cancel"):
        return ((),), []
    routes = ("LRL", "RLR") if route == "either" else (route,)
    choices = []
    for moves in routes:
        state, path = list(start), []
        for letter in moves:
            (empty,) = set(range(3)) - set(state)
            state["LR".index(letter)] = empty
            path.append(tuple(state))
        choices.append(tuple(path))
    size = len(choices[0])
    return tuple(choices), {"off": [], "end": [size], "each": list(range(1, size + 1))}[
        frequency
    ]


def outcome(key, scenes):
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
    allowed, required = expected(key, start)
    allowed_items = set(
        "LR"
        if key[0] == "either"
        else key[0]
        if key[0] not in ("cancel", "reject")
        else ""
    )
    fixed_drift = 0.0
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
            if "LR"[k] not in allowed_items:
                fixed_drift = max(
                    fixed_drift, dist(scene["objects"][i], first["objects"][i])
                )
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
    if fixed_drift > 0.005:
        violations.append([tick, "protected object displaced"])
    if positions not in allowed:
        violations.append([tick, "wrong intermediate or final placement"])
    if not stable or sites != current or in_air:
        violations.append([tick, "unstable terminal poses"])
    if schedule != required or pushing or not scenes[-1]["up"]:
        violations.append([tick, "wrong press count, timing or release"])
    return dict(
        initial=list(start),
        fixed_mm=round(1000 * fixed_drift, 4),
        moves=moves,
        presses=presses,
        releases=releases,
        final=list(sites),
        violations=violations,
        physical=not violations,
    )
