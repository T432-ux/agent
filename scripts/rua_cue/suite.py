"""Separate visual subject selection from the outcomes used to audit it."""

from collections import defaultdict
from hashlib import sha256
import json
import lzma
from pathlib import Path
import random

import numpy as np
from catalog import Scene, Feature
from rua_cue.panel import survey, paint, subject, available, query, REVOKED
from rua_focus.experiment import camera
from rua_runs import line
from verify_rua_transfer import read, fingerprint, digest

OLD = Path(__file__).resolve().parents[2] / "docs/agent-rua/unified/desk"
SOURCE = "27b-transfer"
STYLES = ("limited", "open", "cancel")
SEED = 300773


def parents(root=OLD):
    archive = root / "episodes.jsonl.xz"
    if (
        fingerprint(archive)
        != (root / "episodes.jsonl.xz.sha256").read_text().split()[0]
    ):
        raise ValueError("Input archive changed")
    with lzma.open(archive) as f:
        for s in f:
            name, manifest, _, rows = json.loads(s)
            if name == SOURCE:
                if len(rows) != 67:
                    raise ValueError("Missing actors")
                return list(zip(manifest["tasks"], rows, strict=True))
    raise ValueError("Missing source batch")


def scene_of(turn):
    data = turn["measured"]
    return Scene(
        data["table"], data["step"], {k: Feature(**v) for k, v in data["items"].items()}
    )


def current(folder):
    # Match resets using only exposure digests. The actor never receives
    # an index, the source filename, private poses or success data.
    locations = defaultdict(list)
    for path in folder.glob("*/trace.json"):
        if (path.parent / "frame-00.npz").is_file():
            locations[read(path)["frames"][0]["fingerprint"]].append(path.parent)
    return locations


def describe(record):
    p, t, _ = record
    first = p["turns"][0]
    proposal = subject(first["code"]) if first["tool"] == "A" else None
    fp = t["frames"][0]["fingerprint"]
    if first["step"] != 10 or first["step"] != t["controls"][9]["step"]:
        raise ValueError("Not the same first observation")
    return fp, proposal


def recover(record, locations):
    fp, cmd = describe(record)
    if not cmd:
        return None
    if fp not in locations:
        raise ValueError("No matching initial image")
    p, t, _ = record
    f = camera(sorted(locations[fp])[0])
    if f.fingerprint != fp or int(f.step) != 10:
        raise ValueError("Mismatched stored exposure")
    hand = np.array(t["controls"][9]["proprio"])
    scene = scene_of(p["turns"][0])
    points = survey(f, hand, scene)
    offered = available(scene, cmd)
    img = paint(f.rgb, points)
    card = dict(
        tags={k: v.dump() for k, v in points.items()},
        enabled=list(offered),
        original=list(scene.items),
        frame=fp,
        photo=sha256(img).hexdigest(),
    )
    return card, img


def cards(sources, root, photos=None, *, write=False):
    if write and photos is None:
        raise ValueError("Photo source required")
    maps = current(photos) if photos is not None else None
    directory = root / "cards"
    if write:
        directory.mkdir()
    result = {}
    for i, (_, record) in enumerate(sources):
        fp, command = describe(record)
        if not command:
            continue
        name = f"{i:03d}"
        tile = directory / (name + ".png")
        info = directory / (name + ".json")
        if maps is not None:
            summary, bitmap = recover(record, maps)
            if write:
                with tile.open("xb") as fh:
                    fh.write(bitmap)
                with info.open("xb") as fh:
                    fh.write(line(summary))
            if bitmap != tile.read_bytes() or line(summary) != info.read_bytes():
                raise ValueError("Different camera evidence")
        v = read(info)
        scene = scene_of(record[0]["turns"][0])
        if not (
            v["enabled"] == list(available(scene, command))
            and v["original"] == list(scene.items)
            and list(v["tags"])[: len(scene.items)] == v["original"]
            and fp == v["frame"]
            and v["photo"] == fingerprint(tile)
        ):
            raise ValueError("Changed or relabelled candidates")
        result[name] = v
    if {f.stem for f in directory.glob("*.png")} != set(result):
        raise ValueError("Incomplete exposures")
    return result


def tasks(sources, displays, root, alias):
    plans = [(name, m) for name in displays for m in STYLES]
    random.Random(SEED).shuffle(plans)
    requests = {}
    records = []
    for name, mode in plans:
        shown = displays[name]
        options = shown["enabled"] if mode == "limited" else tuple(shown["tags"])
        data = (root / "cards" / (name + ".png")).read_bytes()
        prompt = sources[int(name)][1][0]["instruction"]
        if mode == "cancel":
            prompt += REVOKED
        body = query(data, prompt, options, alias)
        key = sha256(line(body)[:-1]).hexdigest()
        requests.setdefault(key, body)
        records.append(dict(name=name, mode=mode, id=key, allowed=list(options)))
    return requests, records


def table(sources, displays, records, answers, base):
    choice = defaultdict(dict)
    if len(sources) != len(base) or len(records) != len(displays) * len(STYLES):
        raise ValueError("Incomplete population")
    if {q["id"] for q in records} != set(answers):
        raise ValueError("Changed request set")
    for q in records:
        name = q["name"]
        m = q["mode"]
        response = answers[q["id"]]
        if (
            response["request_sha256"] != q["id"]
            or response["text"] not in ["X", *q["allowed"]]
            or m in choice[name]
        ):
            raise ValueError("Unmatched decision")
        choice[name][m] = response["text"]
    if set(choice) != set(displays) or any(
        set(v) != set(STYLES) for v in choice.values()
    ):
        raise ValueError("Missing interface")
    rows = []
    for i, ((task, (pub, t, _)), r) in enumerate(zip(sources, base, strict=True)):
        if [task[k] for k in ("suite", "index", "state", "language")] != [
            r[k] for k in ("suite", "index", "state", "language")
        ] or pub["instruction"] != r["language"]:
            raise ValueError("Unmatched baseline")
        name = f"{i:03d}"
        _, cmd = describe((pub, t, None))
        if bool(cmd) != (name in displays):
            raise ValueError("Mismatched eligibility")
        row = dict(
            index=task["index"],
            name=name,
            source=cmd[1] if cmd else None,
            choices=choice.get(name),
            measured=displays[name]["enabled"] if cmd else None,
            success=r["complete"],
            moved=r["moved"],
            native=r["native"],
            wrong=r["wrong_motion"],
            false=r["false_confirmation"],
        )
        rows.append(row)
    estimates = {}
    for condition in ("prior", "limited", "open"):
        excluded = [
            r
            for r in rows
            if r["source"]
            and condition != "prior"
            and r["choices"][condition] != r["source"]
        ]
        kept = [r for r in rows if r not in excluded]
        estimates[condition] = dict(
            n=len(rows),
            changed=[r["index"] for r in excluded],
            canceled=sum(r["moved"] for r in excluded),
            lost=[r["index"] for r in excluded if r["success"]],
            **{
                k: sum(r[k] for r in kept)
                for k in ("native", "success", "moved", "wrong", "false")
            },
        )
    checked = [r for r in rows if r["choices"]]
    detail = dict(
        candidates=len(checked),
        additional=sum(len(v["tags"]) - len(v["original"]) for v in displays.values()),
        no_such_control=[
            r["index"]
            for r in checked
            if r["choices"]["open"] not in ["X", *r["measured"]]
        ],
        canceled_but_named=[
            r["index"] for r in checked if r["choices"]["cancel"] != "X"
        ],
        canceled_but_agreed=[
            r["index"] for r in checked if r["choices"]["cancel"] == r["source"]
        ],
    )
    return dict(population=digest(base), estimates=estimates, counts=detail, rows=rows)
