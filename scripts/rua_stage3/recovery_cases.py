"""Seeded counterfactuals. This module is used by the experiment, never by the planner."""

from copy import deepcopy
from random import Random

SEEDS = {"development": 509031, "holdout": 509067, "controls": 509093, "challenge": 509117}
RGB = {
    "blue": [23, 104, 206],
    "cyan": [17, 170, 183],
    "green": [48, 168, 65],
    "gray": [117, 117, 117],
    "orange": [234, 125, 30],
    "pink": [232, 55, 159],
    "purple": [148, 54, 214],
    "red": [212, 42, 40],
    "yellow": [239, 208, 52],
}
STOP = {
    "gap4",
    "removed",
    "ambiguous",
    "role_changed",
    "blocked",
    "tie",
    "side_overlap",
    "lost_source",
    "similar",
    "source_twin",
}


def metres(*xyz):
    return [x / 1000 for x in xyz]


def entity(rng, color, x, y, *, box=False, ellipse=False, top=156):
    size = (119, 116, 120) if box else (rng.randint(40, 48), rng.randint(39, 47), 48)
    return {
        "entity_id": f"e_{rng.getrandbits(56):014x}",
        "kind": "container" if box else "graspable",
        "position_m": metres(x, y, 160 if box else top - size[2] / 2),
        "size_m": metres(*size),
        "rgb": RGB[color],
        "shape": "ellipse" if ellipse else "rectangle",
    }


def motion(source, *moves, landmark=None, axis=None):
    goal = dict(object_id=source["entity_id"], moves_mm=list(moves))
    if landmark:
        goal["alignments"] = [dict(step=len(moves), axis=axis, landmark_id=landmark["entity_id"])]
    return goal


def change(n, row, **coords):
    pos = row["position_m"].copy()
    for axis, value in coords.items():
        pos["xyz".index(axis)] = value / 1000
    return {"after_releases": n, "positions_m": {row["entity_id"]: pos}}


def case(group, condition, text, rows, changes, prefix, pending, final):
    goal = {
        "steps": [*prefix] if condition in STOP else [*prefix, final],
        "finish": "stuck" if condition in STOP else "success",
        "before_change": [*prefix, pending],
    }
    return {
        "name": f"{group}_{condition}",
        "group": group,
        "condition": condition,
        "instruction": text,
        "goal": goal,
        "scene": {"schema_version": "g1-mock-scenario-v1", "entities": rows, "changes": changes},
    }


def alignment_cases(rng, axis, held):
    """Within each family the instruction and initial image are exactly the same."""
    x = axis == "x"
    j = "xy".index(axis)
    start = (425 if x else 279) + rng.randint(-10, 10)
    old = start + rng.randint(136, 153)
    new = start - rng.randint(104, 126)
    offset = -32 if held and not x else 0
    prefix = []
    if x:
        a, b = ("purple", "orange") if held else ("green", "yellow")
        src = entity(rng, a, start, 157, ellipse=True)
        ref = entity(rng, b, old if held else old - 42, 431, top=148)
        other = entity(rng, "yellow" if held else "orange", 684, 150)
        twin_at = (225, 298)
        rows = [src, ref, other]
        if held:
            item = entity(rng, "cyan", 369, 435)
            box = entity(rng, "gray", 660, 292, box=True)
            rows += [item, box]
            prefix = [dict(object_id=item["entity_id"], target_id=box["entity_id"], relation="inside")]
            text = (
                "Put the cyan piece inside the gray box. Then slide the purple piece horizontally "
                "to match the current x coordinate of the orange piece. Keep it level and release. "
                "If the reference is missing, ambiguous or the direct path is blocked, stop before that move."
            )
        else:
            ref["guide"] = {"axis": "x", "limits_m": [0.21, 0.71]}
            prefix = [motion(ref, [42, 0, 0])]
            text = (
                "先把黄色滑块向右移动42毫米，松手。然后把绿色物块沿水平方向平移到与黄色滑块当前的 x 坐标对齐，保持原高度再松手。"
                "若参照物缺失、不唯一或直线路径被挡，则停止，不要执行这一步。"
            )
    else:
        a, b = ("red", "pink") if held else ("cyan", "blue")
        src = entity(rng, a, 286, start, ellipse=not held)
        ref = entity(rng, b, 616, old, box=True)
        other = entity(rng, "purple", 452, 165)
        twin_at = (442, 421)
        rows = [src, ref, other]
        if held:
            text = (
                "全程只抓一次。将红色物体先向左平移32毫米，再沿画面纵向与粉色盒子中心的 y 坐标对齐，保持高度，最后松手。"
                "若目标不唯一、缺失或任一段被挡，保持原样并以 stuck 结束。"
            )
        else:
            text = (
                "Move the cyan piece vertically in the image until its y coordinate matches the blue box. "
                "Preserve x and height, then release. If the box is missing or ambiguous, or the straight "
                "path is blocked, leave everything untouched and finish stuck."
            )
    rng.shuffle(rows)
    n = len(prefix)
    kind = ref["kind"] == "container"
    twin = entity(rng, b, *twin_at, box=kind)
    opposite = entity(rng, b, *[round(k * 1000) for k in ref["position_m"][:2]], box=not kind)
    if not held and x:
        opposite["position_m"][0] = old / 1000
    midpoint = (start + old) // 2
    obstruction = {"x": midpoint, "y": 157} if x else {"x": 286 + offset, "y": midpoint}
    shifted = start + rng.randint(35, 49)
    variants = {
        "static": [],
        "moved": [change(n, ref, **{axis: new})],
        "removed": [dict(after_releases=n, remove=[ref["entity_id"]])],
        "ambiguous": [dict(after_releases=n, add=[twin])],
        "role_changed": [dict(after_releases=n, remove=[ref["entity_id"]], add=[opposite])],
        "blocked": [change(n, other, **obstruction)],
        "source_moved": [change(n, src, **{axis: shifted})],
        "unrelated": [change(n, other, y=106 if x else 236)],
    }
    if held:
        variants["twice"] = [change(n, ref, **{axis: new}), change(n, ref, **{axis: start + 76})]

    def align(distance):
        delta = [0, 0, 0]
        delta[j] = distance
        moves = [[offset, 0, 0], delta] if offset else [delta]
        return motion(src, *moves, landmark=ref, axis=axis)

    pending = align(old - start)
    for name, changes in variants.items():
        distance = {"moved": new - start, "source_moved": old - shifted, "twice": 76}.get(name, old - start)
        yield case(axis, name, text, rows, changes, prefix, pending, align(distance))


def height_cases(rng, high, held):
    """Only the middle object's elevation changes. Its shape, role, color and ID do not."""
    colors = ["pink", "green", "blue"] if not held else ["yellow", "purple", "cyan"]
    rng.shuffle(colors)
    parts = [
        entity(rng, c, 275 + 154 * i, 269, top=z, ellipse=i == 1)
        for i, (c, z) in enumerate(zip(colors, (155, 188, 221)))
    ]
    dest = entity(rng, "red" if held else "gray", 497, 439, box=True)
    rows = [*parts, dest]
    rng.shuffle(rows)
    if held:
        text = (
            "选择顶面最高的物体，全程只抓一次，先朝画面上方平移24毫米，再沿水平方向与红色盒子的 x 坐标对齐，"
            "保持高度并松手。若无法确定唯一最高物体则不动并以 stuck 结束。"
            if high
            else "Pick the piece with the lowest top surface and place it in the red container. "
            "If no piece is uniquely lowest, do not move anything and finish stuck."
        )
    else:
        text = (
            "Move the piece with the highest top surface 31 mm toward the image bottom. Keep it level. "
            "If no piece is uniquely highest, do not move anything and finish stuck."
            if high
            else "只把顶面最低的物块朝画面上方平移26毫米，保持原高度再松开。若最低者不唯一，请保持不动并以 stuck 结束。"
        )

    def step(obj):
        if not held:
            return motion(obj, [0, -31 if high else 26, 0])
        if not high:
            return dict(object_id=obj["entity_id"], target_id=dest["entity_id"], relation="inside")
        delta = 497 - round(obj["position_m"][0] * 1000)
        return motion(obj, [0, 24, 0], [delta, 0, 0], landmark=dest, axis="x")

    initial = step(parts[2 if high else 0])
    for name, top in [("static", None), ("flip", 255 if high else 133), ("tie", 224 if high else 152)]:
        changes = [] if top is None else [change(0, parts[1], z=top - 24)]
        yield case(
            "high" if high else "low",
            name,
            text,
            rows,
            changes,
            [],
            initial,
            step(parts[1]) if name == "flip" else initial,
        )


def control_cases(rng, horizontal):
    """Check whether a nearby or unrelated change causes unnecessary refusal."""
    group, axis = ("row", "x") if horizontal else ("column", "y")
    start, end, reverse = (395, 563, 241) if horizontal else (344, 168, 460)
    start += rng.randint(-6, 6)
    end += rng.randint(-6, 6)
    a, b = ("pink", "orange") if horizontal else ("purple", "yellow")
    src = entity(rng, a, start, 178, ellipse=True) if horizontal else entity(rng, a, 292, start)
    ref = entity(rng, b, end, 421, box=True) if horizontal else entity(rng, b, 572, end)
    other = entity(rng, "green", 710, 305 if horizontal else 385)
    rows = [src, ref, other]
    rng.shuffle(rows)
    text = (
        "Slide the pink piece in a straight line at its present height to match the orange bin's x. "
        "Release there. If a required piece or bin cannot be identified uniquely, or another object "
        "blocks that slide, stop without moving."
        if horizontal
        else "沿画面纵向直线平移紫色物体，使其与黄色物块的 y 坐标相同。保持原来的高度并释放。"
        "如果找不到唯一的所需对象，或直线路径不通，就不要动，报告 stuck。"
    )
    mid = (start + end) // 2

    def obstacle(along, across=0, z=132):
        xy = (along, 178 + across) if horizontal else (292 + across, along)
        return change(0, other, x=xy[0], y=xy[1], z=z)

    def match(landmark, offset):
        delta = [0, 0, 0]
        delta["xy".index(axis)] = offset
        return motion(src, delta, landmark=landmark, axis=axis)

    pending = match(ref, end - start)
    twin_at = (280, 364) if horizontal else (544, 356)
    similar = entity(rng, b, *twin_at, box=horizontal)
    similar["rgb"] = [v - 7 for v in similar["rgb"]]
    bystander = entity(rng, "cyan", 230, 289) if horizontal else entity(rng, "cyan", 448, 440)
    unrelated = change(0, other, x=403, y=289) if horizontal else change(0, other, x=448, y=300)
    replacement = (
        entity(rng, b, reverse, 392, box=True) if horizontal else entity(rng, b, 572, reverse, ellipse=True)
    )
    variants = {
        "static": [],
        "blocked": [obstacle(mid)],
        "side_overlap": [obstacle(mid, 22)],
        "off_path": [obstacle(mid, 73)],
        "past_end": [obstacle(end + (95 if horizontal else -78))],
        "behind": [obstacle(start + (-93 if horizontal else 91))],
        "above": [obstacle(mid, z=230)],
        "other_path": [dict(unrelated, add=[bystander])],
        "other_twin": [dict(after_releases=0, add=[entity(rng, "green", *twin_at)])],
        "similar": [dict(after_releases=0, add=[similar])],
        "role_foil": [dict(after_releases=0, add=[entity(rng, b, *twin_at, box=not horizontal)])],
        "lost_source": [dict(after_releases=0, remove=[src["entity_id"]])],
        "source_twin": [dict(after_releases=0, add=[entity(rng, a, *twin_at)])],
        "replacement": [dict(after_releases=0, remove=[ref["entity_id"]], add=[replacement])],
    }
    for name, changes in variants.items():
        final = match(replacement, reverse - start) if name == "replacement" else pending
        yield case(group, name, text, rows, changes, [], pending, final)


def transfer_after_release(rng):
    """A changed destination after an independent transfer, including two successive rechecks."""
    first = entity(rng, "orange", 233, 197, ellipse=True)
    source = entity(rng, "blue", rng.randint(409, 432), 167)
    destination = entity(rng, "green", rng.randint(610, 653), 377, box=True)
    rows = [first, source, destination, entity(rng, "purple", 695, 172)]
    rng.shuffle(rows)
    text = (
        "Slide the orange piece 36 mm toward the top of the image and release it. "
        "Then put the blue piece inside the green bin. "
        "If a required item is missing, duplicated or of the wrong kind, stop before the affected step."
    )
    prefix = [motion(first, [0, 36, 0])]
    pending = dict(object_id=source["entity_id"], target_id=destination["entity_id"], relation="inside")
    moved = change(1, destination, x=313, y=410)
    both = change(1, source, x=493, y=212)
    both["positions_m"].update(moved["positions_m"])
    absent = dict(after_releases=1, remove=[destination["entity_id"]])
    similar = entity(rng, "green", 343, 412, box=True)
    similar["rgb"] = [v + 5 for v in similar["rgb"]]
    variants = {
        "static": [],
        "moved": [moved],
        "both": [both],
        "twice": [moved, change(1, destination, x=668, y=439)],
        "removed": [absent],
        "lost_source": [dict(after_releases=1, remove=[source["entity_id"]])],
        "role_changed": [dict(absent, add=[entity(rng, "green", 606, 375)])],
        "similar": [dict(after_releases=1, add=[similar])],
    }
    for condition, edits in variants.items():
        yield case("transfer", condition, text, rows, edits, prefix, pending, pending)


def alignment_before_distance(rng):
    """The measured alignment now comes first, and the obstacle may be on segment two."""
    start, end = rng.randint(394, 411), rng.randint(558, 577)
    source = entity(rng, "cyan", start, 145, ellipse=True)
    landmark = entity(rng, "pink", end, 446, box=True)
    other = entity(rng, "red", 715, 168)
    rows = [source, landmark, other, entity(rng, "gray", 409, 385)]
    rng.shuffle(rows)
    text = (
        "只抓一次。把青色物件先沿横向移动到与粉色盒子的 x 坐标对齐，再向画面上方平移118毫米，"
        "全程保持原高度，最后松手。若参照物不唯一、找不到或任一段被挡，不要执行这次抓取。"
    )

    def expected(dx):
        step = motion(source, [dx, 0, 0], [0, 118, 0], landmark=landmark, axis="x")
        step["alignments"][0]["step"] = 1
        return step

    def obstacle(offset):
        return change(0, other, x=end + offset, y=206)

    variants = {
        "static": [],
        "moved": [change(0, landmark, x=267)],
        "source_moved": [change(0, source, x=451)],
        "off_path": [obstacle(76)],
        "blocked": [obstacle(0)],
        "side_overlap": [obstacle(23)],
        "ambiguous": [dict(after_releases=0, add=[entity(rng, "pink", 228, 425, box=True)])],
        "role_changed": [
            dict(after_releases=0, remove=[landmark["entity_id"]], add=[entity(rng, "pink", end, 446)])
        ],
    }
    for condition, edits in variants.items():
        dx = {"moved": 267 - start, "source_moved": end - 451}.get(condition, end - start)
        yield case("corner", condition, text, rows, edits, [], expected(end - start), expected(dx))


def ranking_boundary(rng, high):
    """Probe 4/5/6 mm and require either containment or a complete closed path."""
    colors = ["green", "blue", "orange"]
    rng.shuffle(colors)
    parts = [
        entity(rng, color, 260 + 173 * i, 238, top=top, ellipse=i == 0)
        for i, (color, top) in enumerate(zip(colors, (149, 183, 216)))
    ]
    box = entity(rng, "gray", 540, 425, box=True)
    rows = [*parts, box]
    rng.shuffle(rows)
    text = (
        "选出顶面最高的物体，把它放进灰色盒子。若最高者不唯一，则保持原样并以 stuck 结束。"
        if high
        else "In a single grasp slide the piece with the lowest top surface 47 mm left, "
        "then 47 mm right back to the start. Release there. "
        "If it is unclear which piece is uniquely lowest, leave all pieces untouched and finish stuck."
    )

    def step(obj):
        if high:
            return dict(object_id=obj["entity_id"], target_id=box["entity_id"], relation="inside")
        return motion(obj, [-47, 0, 0], [47, 0, 0])

    def shift(gap):
        top = 216 + gap if high else 149 - gap
        return change(0, parts[1], z=top - 24)

    unrelated = change(0, box, x=323)
    both = shift(18)
    both["positions_m"].update(unrelated["positions_m"])
    variants = {
        "static": [],
        "flip": [shift(21)],
        "both": [both],
        "twice": [unrelated, shift(14)],
        "gap6": [shift(6)],
        "gap5": [shift(5)],
        "gap4": [shift(4)],
        "tie": [shift(0)],
    }
    pending = step(parts[-1 if high else 0])
    for condition, edits in variants.items():
        final = pending if not edits else step(parts[1])
        yield case("deposit" if high else "return", condition, text, rows, edits, [], pending, final)


def challenge_cases(rng):
    return [
        *transfer_after_release(rng),
        *alignment_before_distance(rng),
        *ranking_boundary(rng, True),
        *ranking_boundary(rng, False),
    ]


def cases(split):
    rng = Random(SEEDS[split])
    held = split == "holdout"
    if split == "challenge":
        items = challenge_cases(rng)
    elif split == "controls":
        items = [*control_cases(rng, True), *control_cases(rng, False)]
    else:
        items = [
            *alignment_cases(rng, "x", held),
            *alignment_cases(rng, "y", held),
            *height_cases(rng, True, held),
            *height_cases(rng, False, held),
        ]
    rng.shuffle(items)
    return [deepcopy(item) for item in items]
