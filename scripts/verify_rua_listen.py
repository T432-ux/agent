"""Validate the live speech 2x2 with the original scoring and frozen comparators."""

import argparse
from collections import Counter
from datetime import datetime
import json
import lzma
from pathlib import Path
import re

from rua_runs import store
from rua_listen.domain import BIAS, MODES, panel
import verify_rua_voice as base

REPORT = base.REPORT / "factors"
if not __debug__:
    raise RuntimeError("Require assertions")


def original(folder):
    plan = base.read(folder / "study.json")
    summary = base.review(folder, plan)
    assert summary == base.read(folder / "summary.json")
    select = {}
    with lzma.open(folder / base.ARCHIVE, "rt", encoding="utf8") as f:
        for line in f:
            name, m, _ = json.loads(line)
            if name in plan["candidates"] and m["version"]["mode"] == "barge":
                key = m["version"]["profile"], m["split"]
                assert key not in select
                select[key] = m, summary["batches"][name]
    return select


def requests(cases, rows):
    """Count exact words at most once per distinct stimulus, with no imputation."""
    texts = {}
    first, follow = 0, 0
    for c, r in zip(cases, rows, strict=True):
        for i, (pcm, text, match) in enumerate(
            zip(c["clips"], r["transcripts"], r["exact"])
        ):
            assert (text, match) == texts.setdefault(pcm, (text, match))
            if i == 0:
                first += int(match)
            else:
                follow += int(match)
    return dict(
        first=first,
        follow=follow,
        unique=len(texts),
        unique_exact=sum(v[1] for v in texts.values()),
    )


def audit(report, plan, parent, models=None, simulate=()):
    inherited = original(parent)
    assert plan["schema"] == "rua-listen-1"
    names = plan["batches"]
    assert (
        names and len(names) == len(set(names)) and set(plan["restarts"]) <= set(names)
    )
    assert set(simulate) <= set(names)
    assert base.fingerprint(parent / base.ARCHIVE) == plan["original"]
    path = report / base.ARCHIVE
    assert path.with_suffix(".xz.sha256").read_text().split() == [
        base.fingerprint(path),
        path.name,
    ]
    protocols = {}
    for split, h in plan["registrations"].items():
        assert split in ("new", "rephrase")
        obj = base.read(report / f"protocol-{split}.json")
        assert base.digest(obj) == h and datetime.fromisoformat(obj["when"]).tzinfo
        protocols[split] = obj["groups"]
    results, stimuli, versions, packs = {}, {}, {}, {}
    if simulate:
        from rua_listen.experiment import live, manifest, domain

        live.cv2.setNumThreads(1)
        synth = live.renderer(models)
    with lzma.open(path, "rt", encoding="utf8") as f:
        for name in names:
            label, m, records = json.loads(f.readline())
            assert label == name
            v = m["version"]
            p, mode, split = v["profile"], v["variant"], m["split"]
            assert name == f"{p}-{mode}-{split}" and mode in MODES
            assert v["server"] == base.spec(p) and v["mode"] == "barge"
            assert (v["hz"], v["pcm_rate"], v["block_ms"], v["horizon"]) == (
                20,
                16000,
                20,
                500,
            )
            assert v["bias"] == (BIAS if mode in ("lexicon", "both") else 0)
            assert v["buttons"] == (mode in ("buttons", "both"))
            assert v == versions.setdefault((p, mode), v)
            assert (
                "scripts/rua_listen/domain.py" in v["sources"]
                and "scripts/rua_listen/experiment.py" in v["sources"]
            )
            for k, h in v["sources"].items():
                assert not Path(k).is_absolute() and ".." not in Path(k).parts
                assert base.fingerprint(base.ROOT / k) == h
            base.check_restart(records, plan["restarts"].get(name, []))
            assert split in ("dev", "new", "rephrase")
            assert m["cases"] == stimuli.setdefault(split, m["cases"])
            if split != "dev":
                assert base.digest(m) == protocols[split][name]
                if mode != "plain":
                    assert f"{p}-{mode}-dev" in results
            old, prior = inherited[p, split if split != "rephrase" else "dev"]
            common = dict(v)
            for field in ("variant", "bias", "buttons"):
                del common[field]
            common["sources"] = {
                k: h
                for k, h in common["sources"].items()
                if not k.startswith("scripts/rua_listen/")
            }
            assert common == old["version"]
            if split != "rephrase":
                assert m["cases"] == old["cases"] and mode != "plain"
                packs.setdefault((p, split), {})["plain"] = prior
            else:
                assert len(m["cases"]) == 20
                assert [(c["voice"], c["family"]) for c in m["cases"]] == [
                    (j, kind)
                    for j in range(4)
                    for kind in ("plain", "switch", "cancel", "tray", "hold")
                ]
            recreate = None
            if name in simulate:
                assert models and m == manifest(split, p, mode, synth)
                recreate = domain.recognizer(models, mode), synth
            rows = []
            for c, r in zip(m["cases"], records, strict=True):
                try:
                    row = base.score(
                        c, r, v, recreate, decorate=panel if v["buttons"] else None
                    )
                    for q in r["requests"]:
                        shown = "Measured buttons in the CURRENT image:" in "\n".join(
                            q["notes"]
                        )
                        assert shown == v["buttons"]
                    rows.append(row)
                except Exception as e:
                    raise RuntimeError(f"{name} {c['name']}") from e
            batch = dict(summary=base.aggregate(rows), rows=rows)
            results[name] = batch
            packs.setdefault((p, split), {})[mode] = batch
        assert not f.read(1)
    comparisons = {}
    for (profile, split), groups in packs.items():
        assert set(groups) == set(MODES)
        for a, b in (("plain", "buttons"), ("lexicon", "both")):
            for first, second in zip(groups[a]["rows"], groups[b]["rows"], strict=True):
                assert first["name"] == second["name"]
                n = min(len(first["transcripts"]), len(second["transcripts"]))
                assert first["transcripts"][:n] == second["transcripts"][:n]
        comparisons[profile + "-" + split] = dict(
            scores={k: v["summary"] for k, v in groups.items()},
            recognition={
                k: requests(stimuli[split], v["rows"]) for k, v in groups.items()
            },
            matched={
                a + "-to-" + b: dict(
                    Counter(
                        str(int(x["success"])) + str(int(y["success"]))
                        for x, y in zip(
                            groups[a]["rows"], groups[b]["rows"], strict=True
                        )
                    )
                )
                for a, b in (
                    ("plain", "lexicon"),
                    ("plain", "buttons"),
                    ("lexicon", "both"),
                    ("buttons", "both"),
                    ("plain", "both"),
                )
            },
        )
    return dict(study=base.digest(plan), batches=results, comparisons=comparisons)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--original", type=Path, default=base.REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--models", type=Path)
    ap.add_argument("--simulate", nargs="*")
    a = ap.parse_args()
    plan = base.read(a.report / "study.json")
    if a.pack_root:
        base.pack(a.pack_root, a.report, plan)
    targets = () if a.simulate is None else a.simulate or plan["batches"]
    summary = audit(a.report, plan, a.original, a.models, targets)
    if a.pack_root:
        store(a.report / "summary.json", summary)
    assert base.read(a.report / "summary.json") == summary
    for key, c in summary["comparisons"].items():
        assert re.fullmatch(r"(?:4b|27b)-(?:dev|new|rephrase)", key)
        print(
            key,
            {
                k: (v["success"], v["n"], v["false_confirmation"])
                for k, v in c["scores"].items()
            },
        )


if __name__ == "__main__":
    main()
