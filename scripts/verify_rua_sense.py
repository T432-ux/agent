"""Audit the reused development replies and measured silhouettes without inference."""

import argparse
from collections import Counter
from itertools import permutations
import json
from math import dist
from unittest.mock import patch

from probe_rua_grounding import source
from probe_rua_terms import fingerprint, mark, picture, read, survey
from report_rua_stage6 import REPORT, ledger
from rua_facets import regions
from rua_sense.intent import decide
from rua_sense.measure import inspect


def evaluate():
    root = REPORT / "facets-probe"
    spec = read(root / "protocol.json")
    log = list(map(json.loads, (root / "answers.jsonl").read_text().splitlines()))
    _, rgb, board, _ = survey()
    n = len(spec["cases"])
    assert n == 66 and len(log) == n + 6
    for i, (text, route, mode) in enumerate(spec["cases"]):
        row = log[i]
        assert row["case"] == i
        proposal, used = decide(rgb, board, text, "27b", log=row["replies"])
        assert all(row["replies"][k] == r for k, r in used.items())
        yield dict(
            kind="interpretation",
            sample=i,
            words=text,
            expected=route + "/" + mode,
            result=mark(route, mode, proposal),
            observations=len(used),
        )
    answers = {r["view"]: r["answer"] for r in log[n:]}
    for case in source():
        if case["skill"] != "S":
            continue
        name = case["view"]
        image = picture(name)
        trace = []

        def locate():
            reply = answers[name]
            body, sha = regions.packet(image, case["text"], "27b")
            assert reply["request_sha256"] == fingerprint(body)
            assert reply["image_sha256"] == sha
            return reply

        items = inspect(image, locate, lambda k, **fields: trace.append(k))
        centres = [
            (x + w / 2, y + h / 2) for x, y, w, h in (p.box for p in items.values())
        ]
        error = (
            min(
                max(dist(p, q) for p, q in zip(centres, order, strict=True))
                for order in permutations(case["centres"])
            )
            if len(centres) == len(case["centres"])
            else None
        )
        yield dict(
            kind="silhouette",
            sample=name,
            words=case["text"],
            expected=len(case["centres"]),
            result="matched" if error is not None and error <= 10 else "miss",
            observations=trace.count("ground"),
            pixels=round(error, 3) if error is not None else None,
            frames=case["sha"],
            evidence="|".join(trace),
        )


def run(write=False):
    with patch("socket.socket.connect", side_effect=AssertionError("Offline only")):
        rows = list(evaluate())
    ledger("sense-probes.csv", rows, write)
    print(dict(Counter(r["result"] for r in rows)))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions are required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    run(parser.parse_args().write)
