"""Score an extra public veto on fixed button proposals without replacing raw scores."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path

from compare_rua_orderpad import REPORT, STYLES, compare
from rua_dojo.protocol import digest, read
from rua_reference_check import conflict
from rua_runs import store
from verify_rua_transfer import ROOT, fingerprint

if not __debug__:
    raise RuntimeError("Enable assertions")


def version():
    files = [Path(__file__).resolve(), ROOT / "scripts/rua_reference_check.py"]
    return {str(f.relative_to(ROOT)): fingerprint(f) for f in files}


def evaluate(plan, rows):
    result = {}
    for style in STYLES:
        counts = Counter()
        vetoes = []
        for r in rows:
            if r["style"] != style:
                continue
            f = plan["frames"][r["index"]]
            words, truth = f["tests"][r["kind"]]
            request = r["accepted"]
            why = conflict(words, list(f["seen"].values()), request)
            if why:
                assert request != ["X"]
                vetoes.append([r["index"], r["kind"], why])
                counts[why] += 1
            after = ["X"] if why else request
            for name, item in (("base", request), ("extra", after)):
                if truth == ["X"]:
                    counts["negative"] += int(name == "base")
                    counts[name + "_negative_stop"] += int(item == ["X"])
                else:
                    counts["positive"] += int(name == "base")
                    counts[name + "_correct_move"] += int(item == truth)
                    counts[name + "_declines"] += int(item == ["X"])
                counts[name + "_wrong_move"] += int(item != ["X"] and item != truth)
        assert counts["base_correct_move"] >= counts["extra_correct_move"]
        assert counts["base_wrong_move"] >= counts["extra_wrong_move"]
        assert counts["negative"] + counts["positive"] == len(plan["frames"]) * 9
        result[style] = dict(
            measures=dict(counts),
            lost_moves=counts["base_correct_move"] - counts["extra_correct_move"],
            blocked_errors=counts["base_wrong_move"] - counts["extra_wrong_move"],
            vetoes=vetoes,
        )
    return result


def summarize(folder):
    prior = compare(folder)
    assert prior == read(folder / "paired.json")
    plan = read(folder / "protocol.json")["plan"]
    groups = {}
    for name in ("4b", "27b", "fast"):
        rows = [
            json.loads(line)
            for line in (folder / (name + ".jsonl")).read_bytes().splitlines()
        ]
        groups[name] = evaluate(plan, rows)
        for style, entry in groups[name].items():
            assert entry["measures"]["base_wrong_move"] == sum(
                prior["measures"][name][style]["false_authorizations"].values()
            )
    return dict(sources=version(), baseline=digest(prior), models=groups)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--split", choices=("dev", "new"))
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--register", type=Path)
    a = ap.parse_args()
    protocol = a.report / "reference-check.json"
    if a.register:
        dev = summarize(a.report / "dev")
        assert read(a.report / "dev" / "veto.json") == dev
        assert not list(a.register.glob("*.jsonl"))
        store(
            protocol,
            dict(
                when=datetime.now(timezone.utc).isoformat(),
                sources=version(),
                dev=digest(dev),
                planned=digest(read(a.register / "protocol.json")),
                outcomes="Freeze the additional veto before new replies. Compare erroneous approvals, correct moves lost, negative declines and positive declines per interface and deployment. No new action or second inference. Preserve all original proposals.",
            ),
        )
        return
    if not a.split:
        ap.error("Use --register or --split")
    folder = a.report / a.split
    out = summarize(folder)
    if a.split == "new":
        reg = read(protocol)
        assert reg["sources"] == version() and reg["planned"] == digest(
            read(folder / "protocol.json")
        )
        assert reg["dev"] == digest(summarize(a.report / "dev"))
        out["registry"] = digest(reg)
    if a.write:
        store(folder / "veto.json", out)
    assert out == read(folder / "veto.json")
    for name, d in out["models"].items():
        print(
            name,
            [
                (
                    k,
                    v["measures"]["base_wrong_move"],
                    v["measures"]["extra_wrong_move"],
                    v["lost_moves"],
                )
                for k, v in d.items()
            ],
        )


if __name__ == "__main__":
    main()
