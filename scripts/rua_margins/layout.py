"""Reason over physical support margins before committing an unordered stack."""

from itertools import permutations
from math import dist

from rua_dojo.arm import Blocked, TABLE
from rua_dojo_follow.relay import choose
from rua_sense.measure import inspect as previous, coherent
from rua_sense.path import choose_axis
from rua_sense.solids import screen, references
from rua_surface.outline import detect


def proposals(rgb, locate, mark):
    try:
        raw = detect(rgb)
        visible, context, extras = screen(rgb, raw)
    except Blocked:
        return previous(rgb, locate, mark)
    primary = [v for k, v in raw.items() if context[k]["clear"]]
    scale = references(primary)
    neighbours = []
    if scale:
        for key, p in raw.items():
            if (
                not context[key]["clear"]
                and context[key]["table"] > 0.80
                and p.residual < 0.20
                and abs(p.width - scale) < 0.055 * scale
                and any(1.15 * scale < dist(q.xy, p.xy) < 2.5 * scale for q in primary)
            ):
                neighbours.append(p)
        primary += neighbours
    distinct = coherent(primary)
    # Never let weak, contrast-normalized fits displace a full group already
    # present as clear, similarly-sized solids in the unmodified observation.
    if len(distinct) >= 3 and max(p.width for p in distinct) < 1.125 * min(
        p.width for p in distinct
    ):
        parts = distinct
    elif len(visible) >= 3:
        parts = coherent(list(visible.values()))
    else:
        return previous(rgb, locate, mark)
    mark(
        "isolation",
        raw={k: v.dump() for k, v in raw.items()},
        context=context,
        recovered=extras,
        neighbours=[p.dump() for p in neighbours],
    )
    return {chr(i + 65): p for i, p in enumerate(sorted(parts, key=lambda q: q.xy))}


def choose_support(arms, cmd, items):
    if cmd.operator != "U":
        return cmd.refs
    if not 2 <= len(cmd.refs) <= 4:
        raise Blocked("Unbounded selection")
    options = []
    for order in permutations(cmd.refs):
        base = items[order[0]]
        floor = TABLE + base.height
        cost = 0.0
        tilt = 0.0
        limit = 0
        for j, key in enumerate(order[1:]):
            source = items[key]
            pending = [items[k] for k in order[j + 2 :]]
            try:
                rt, via = choose(arms, source, base, floor, pending)
                first, _ = choose_axis(rt, [base, *pending])
                cost += first.cost + max(0, source.width - base.width) * 8
                if via:
                    next_leg, _ = choose_axis(via.proposed, [base, *pending])
                    cost += next_leg.cost
                    limit += 1
                last = via.proposed if via else rt
                tilt = max(tilt, last.place.tilt)
            except Blocked:
                break
            floor += source.height
        else:
            # Prefer fewer regrips and vertical final placements. There must
            # still be a complete feasible route for every remaining member.
            options.append(((limit, round(tilt, 5), cost), order))
    if not options:
        raise Blocked("No complete reachable sequence with room to close")
    return min(options)[1]
