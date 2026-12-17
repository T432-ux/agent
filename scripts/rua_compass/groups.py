"""Check visual equivalence until branching and account for every case."""

from collections import defaultdict
from math import ceil
from statistics import median

from rua_relative.protocol import digest
from rua_relative.pairs import identifier, replay_ask
from .judge import score
from .mail import Inbox
from .simulation import run, MODES


class Replay(Inbox):
    """Replay the observed arrival cycle of a real, asynchronous response."""

    def __init__(self, ask, public):
        super().__init__(ask)
        self.until = (public["request"] or {}).get("read")
        self.clock = public["timing"]

    def ready(self, tick):
        if self.until is None or tick < self.until:
            return None
        self.request.setdefault("read", tick)
        return self.request["reply"]["text"]

    def trace(self):
        return self.clock


def modes(paced):
    return ("serial", "overlap") if paced else MODES


def settings(item, paced):
    # Alternate the first arm of the comparison across scenes.
    seq = modes(paced)
    k = item.scenario.index % len(seq)
    return seq[k:] + seq[:k]


def collect(items, alias, ask, paced):
    saved = {}
    rows = []
    for item in items:
        if item.group != items[0].group:
            raise ValueError("Can only share queries inside a single layout")
        branch = {}
        for mode in settings(item, paced):
            index = 0

            def exact(body):
                nonlocal index
                key = identifier(body)
                initial = index == 0
                index += 1
                # Paced corrections require fresh inference and true delays.
                # Only the pre-motion instruction is common to all of them.
                if paced and not initial:
                    return ask(body)
                if key not in saved:
                    saved[key] = ask(body)
                return saved[key]

            pub, priv = run(item, mode, alias, exact, paced=paced)
            branch[mode] = dict(public=pub, private=priv, score=score(item, pub, priv))
        rows.append(branch)
    validate(items, rows, alias, paced)
    return rows


def run_again(item, old):
    public = old["public"]
    actor = public["proposal_alias"]
    known = [public["proposal"]]
    if public["request"]:
        known.append(public["request"]["reply"])
    ask = replay_ask({r["request_sha256"]: r for r in known})
    history = Replay(ask, public) if public["timing"] else None
    pub, priv = run(item, public["mode"], actor, ask, history=history)
    if digest(dict(public=pub, private=priv, score=score(item, pub, priv))) != digest(
        old
    ):
        raise ValueError("Different counterfactual reconstruction")


def validate(items, rows, alias, paced):
    seen = {}
    initial = set()
    prefix = set()
    flags = []
    for instance, row in zip(items, rows, strict=True):
        if tuple(row) != settings(instance, paced):
            raise ValueError("Missing or reordered policy")
        for policy, result in row.items():
            pub = result["public"]
            audit = result["private"]
            if (
                pub["mode"] != policy
                or pub["proposal_alias"] != alias
                or bool(pub["timing"]) != paced
            ):
                raise ValueError("Different policy")
            if score(instance, pub, audit) != result["score"]:
                raise ValueError("Different score")
            t = audit["at"].get("change")
            initial.add(digest([pub["frame"], pub["proposal"], t]))
            prefix.add(digest([pub["commands"][:t], audit["poses"][:t]]))
            for reply in [pub["proposal"]] + (
                [pub["request"]["reply"]] if pub["request"] else []
            ):
                if not paced and reply != seen.setdefault(
                    reply["request_sha256"], reply
                ):
                    raise ValueError("Unmatched common inference")
            if policy == "overlap" and pub["request"]:
                flags.append(pub["request"]["request"])
    if len(initial) != 1 or len(prefix) != 1 or len(set(flags)) > 1:
        raise ValueError("The future changed an earlier state or decision")
    slides = [j for j, item in enumerate(items) if item.condition == "slide"]
    if len(slides) != 2:
        raise ValueError("Need opposing interventions")
    a, b = slides
    for policy in modes(paced):
        branches = [rows[j][policy] for j in slides]
        times = [p["private"]["at"].get("touch") for p in branches]
        if not paced and times[0] != times[1]:
            raise ValueError("Changed timing under mirrored interventions")
        if None not in times:
            cut = min(times)
            actors = [p["public"] for p in branches]
            if (
                actors[0]["commands"][:cut] != actors[1]["commands"][:cut]
                or branches[0]["private"]["poses"][: cut + 1]
                != branches[1]["private"]["poses"][: cut + 1]
            ):
                raise ValueError("Changed early physical state")
            views = [
                [v["fingerprint"] for v in p["result"]["frames"] if v["tick"] <= cut]
                for p in actors
            ]
            if views[0] != views[1]:
                raise ValueError("Unmatched images before the slide")


def measure(seq):
    ordered = sorted(x for x in seq if x is not None)
    if not ordered:
        return dict(n=0)
    return dict(
        n=len(ordered),
        median=round(median(ordered), 3),
        p95=round(ordered[ceil(0.95 * len(ordered)) - 1], 3),
        maximum=round(ordered[-1], 3),
    )


def summarize(groups, runs, alias, paced):
    grade = defaultdict(list)
    pairs = defaultdict(int)
    changes = defaultdict(list)
    for items, rows in zip(groups, runs, strict=True):
        validate(items, rows, alias, paced)
        for m in modes(paced):
            pair = [
                r[m]["score"]["success"]
                for x, r in zip(items, rows)
                if x.condition == "slide"
            ]
            pairs[m] += int(all(pair))
        for item, row in zip(items, rows, strict=True):
            for m, one in row.items():
                grade[item.condition, m].append(one)
            if item.condition == "slide":
                old = row["serial"]["score"]
                new = row["overlap"]["score"]
                if old["success"] and new["success"]:
                    key = "resume_ms" if paced else "resume_ticks"
                    a, b = (old["clock"], new["clock"]) if paced else (old, new)
                    changes[key].append(round(a[key] - b[key], 3))
                if old["success"] != new["success"]:
                    changes["lost" if old["success"] else "gained"].append(
                        item.scenario.index
                    )
    info = {"pairs": dict(pairs), "layouts": len(groups), "difference": dict(changes)}
    for (kind, mode), entries in grade.items():
        v = [item["score"] for item in entries]
        amt = {
            k: sum(bool(item[k]) for item in v)
            for k in (
                "success",
                "plan",
                "first",
                "wrong",
                "false",
                "visible",
                "understood",
                "ui_halted",
            )
        }
        amt.update(
            n=len(entries),
            error=measure(t["terminal"] for t in v),
            wait=measure(t["resume_ticks"] for t in v if t["success"]),
            calls=sum(bool(r["public"]["request"]) for r in entries),
        )
        if paced:
            amt["clock"] = {
                k: measure(
                    t["clock"].get(k) for t in v if k != "resume_ms" or t["success"]
                )
                for k in ("hold_ms", "resume_ms", "stop_ms")
            }
            amt["clock"]["slow"] = sum(t["clock"]["slow"] for t in v)
            amt["clock"]["cycles"] = sum(t["clock"]["cycles"] for t in v)
        info.setdefault(kind, {})[mode] = amt
    return info
