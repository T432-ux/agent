"""Action arguments are selected from measured parts, independently of the request."""

import json
import re


OPS = {
    "open": "O",
    "close": "C",
    "turn on": "T",
    "turn off": "F",
    "place": "G",
    "inside": "I",
    "left": "L",
    "right": "R",
    "push": "P",
}
LABEL = {
    "pull": "sliding handle",
    "plane": "flat platform",
    "rim": "round edge",
    "tab": "narrow control",
    "stem": "narrow stem",
    "cap": "cap",
    "pinch": "body",
    "wide": "broad surface",
}
EXPLAIN = {
    "open": "slide this handle open",
    "close": "slide this handle shut",
    "turn on": "rotate this control on",
    "turn off": "rotate this control off",
    "place": "put object on support",
    "inside": "put object into container (for a drawer, select its handle)",
    "left": "put object on table left of reference",
    "right": "put object on table right of reference",
    "push": "push object along table in front of reference",
}
GUIDE = (
    "Operate the highlighted controls in this simulated workspace. Match the request to the image. "
    "Use the ACTION and letter buttons exactly as shown. The same letter follows the same part. The front is toward the bottom of the image. "
    "Do not invent extra actions. If more than one is requested, separate actions with a semicolon. "
    "A handle names its drawer even when the drawer is open. A platform can be part of a larger object. "
    "You can select visible parts even if partly covered. X declines an impossible, ambiguous or cancelled request. "
    "Return only the buttons in order."
)
TOOLS = {
    "bin": "open the product picker for one or two items into one open basket or bin",
    "rim": "open the rim picker for a single bowl onto a round plate; a bowl can start inside an already open drawer",
}


def candidates(items, table):
    pulls = [k for k, p in items.items() if p.form == "pull"]
    knobs = [
        k
        for k, p in items.items()
        if p.form == "tab" and p.length >= 0.032 and p.width <= 0.055
    ]
    jars = [k for k, p in items.items() if p.form == "rim"]
    grasp = [
        k
        for k, p in items.items()
        if k in jars or (p.form in ("pinch", "stem", "cap", "tab") and p.width <= 0.073)
    ]
    surfaces = [k for k, p in items.items() if p.form in ("rim", "plane")]
    low = [k for k in jars if items[k].top - table <= 0.060]
    return {
        "open": (pulls,),
        "close": (pulls,),
        "turn on": (knobs,),
        "turn off": (knobs,),
        "place": (grasp, surfaces),
        "inside": (grasp, pulls + surfaces),
        "left": (grasp, list(items)),
        "right": (grasp, list(items)),
        "push": (low, list(items)),
    }


def affordances(items, table):
    return {
        name: groups
        for name, groups in candidates(items, table).items()
        if all(groups) and (len(groups) == 1 or len(set(groups[0] + groups[1])) > 1)
    }


def handle_rank(item, items):
    """Relative height among collinear rails, without assuming a fixed drawer count."""
    if item.form != "pull":
        return ""
    peers = [
        p
        for p in items.values()
        if p.form == "pull"
        and sum(a * b for a, b in zip(p.normal, item.normal, strict=True)) > 0.94
        and abs(
            (p.xy[0] - item.xy[0]) * item.normal[1]
            - (p.xy[1] - item.xy[1]) * item.normal[0]
        )
        < 0.065
    ]
    if len(peers) < 2 or any(
        p is not item and abs(p.top - item.top) < 0.025 for p in peers
    ):
        return ""
    rank = 1 + sum(p.top > item.top for p in peers)
    title = (
        "highest"
        if rank == 1
        else "lowest"
        if rank == len(peers)
        else "middle"
        if len(peers) == 3
        else f"level {rank} from top"
    )
    gap = sum(
        sum(a * b for a, b in zip(p.xy, item.normal, strict=True)) for p in peers
    ) / len(peers)
    extension = sum(a * b for a, b in zip(item.xy, item.normal, strict=True)) - gap
    return " (" + title + (", projecting" if extension > 0.045 else "") + ")"


def syntax(menu, pickers=()):
    options = ['"X"'] + [json.dumps(k) for k in pickers]
    actions = []
    for name, groups in menu.items():
        cmd = [json.dumps(name)]
        for keys in groups:
            cmd.append("(" + " | ".join(json.dumps(" " + k) for k in keys) + ")")
        actions.append(" ".join(cmd))
    if actions:
        options.append('command (";" command)? (";" command)?')
    return (
        "root ::= "
        + " | ".join(options)
        + "\n"
        + ("command ::= " + " | ".join(actions) + "\n" if actions else "")
    )


def interpret(text, menu):
    if text == "X":
        return text
    if not isinstance(text, str) or not 1 <= len(text.split(";")) <= 3:
        raise ValueError("Expected one to three typed actions")
    output = []
    for word in text.split(";"):
        hit = re.fullmatch(r"([a-z]+(?: [a-z]+)?) ([A-T])(?: ([A-T]))?", word)
        if not hit or hit[1] not in menu:
            raise ValueError("No such action")
        args = [x for x in hit.groups()[1:] if x]
        pools = menu[hit[1]]
        if len(args) != len(pools) or not all(
            x in y for x, y in zip(args, pools, strict=True)
        ):
            raise ValueError("Reference not offered for this argument")
        # Keep duplicate references visible for the ordinary motion pre-check.
        output.append(OPS[hit[1]] + "".join(args))
    return ".".join(output)


def packet(frame, scene, words, profile, mode="actions", *, rejected=None):
    from commands import packet as tagged

    if mode not in ("actions", "desk"):
        raise ValueError("Unknown interface")
    body, meta = tagged(frame, scene, words, profile, "metric")
    menu = affordances(scene.items, scene.table)
    notes = [
        "Tags with approximate measurements in mm. Right, back, height above the work surface, length, width."
    ]
    for k, p in scene.items.items():
        dims = [
            round(x * 1000)
            for x in (p.xy[1], -p.xy[0], p.top - scene.table, p.length, p.width)
        ]
        notes.append(
            k
            + " "
            + LABEL[p.form]
            + handle_rank(p, scene.items)
            + " "
            + " ".join(map(str, dims))
        )
    notes.append("Available controls. Choose one letter in each bracket.")
    blocked = (rejected or {}).get("tool")
    extra = [k for k in TOOLS if mode == "desk" and k != blocked]
    for name in extra:
        notes.append(name + " = " + TOOLS[name])
    for name, groups in menu.items():
        notes.append(
            name
            + " "
            + " ".join("[" + " ".join(x) + "]" for x in groups)
            + " = "
            + EXPLAIN[name]
        )
    if rejected:
        notes.append(
            "Before any motion, the measured check rejected "
            + blocked
            + ": "
            + rejected["reason"]
            + ". Choose a different control or X."
        )
    body["messages"][0]["content"] = GUIDE
    if mode == "desk":
        body["messages"][0]["content"] += (
            " Prefer the product or rim picker for direct transfers of the described kind. Each picker handles its entire task alone."
        )
    body["messages"][1]["content"][-1]["text"] = "\n".join(
        [*notes, "Request: " + words]
    )
    body.update(grammar=syntax(menu, extra), max_tokens=18)
    return body, dict(
        **{k: val for k, val in meta.items() if k != "notes"}, notes=notes
    )


def select(frame, scene, words, profile, mode, *, complete=None):
    if mode != "actions":
        raise ValueError("This call accepts a program only")
    if complete is None:
        from decide import complete
    body, meta = packet(frame, scene, words, profile, mode)
    answer = complete(body, profile)
    raw = answer["text"]
    return {
        **meta,
        **answer,
        "buttons": raw,
        "text": interpret(raw, affordances(scene.items, scene.table)),
    }
