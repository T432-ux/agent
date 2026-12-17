"""Compare same-step wrist and oblique requests on recorded, unconfirmed final deposits.

This is a retrospective intervention. Scores of the frozen controllers never
change. Controllers and decisions are not re-run or re-selected here.
"""

import argparse
import json
import lzma
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from verify_rua_compact import ROOT, ARCHIVE, score, digest, fingerprint, read
from verify_rua_coverage import MODELS


def select(view, coverage, model):
    seen = set()
    for directory in (view, coverage / model):
        f = directory / ARCHIVE
        assert fingerprint(f) == f.with_suffix(".xz.sha256").read_text().split()[0]
        with lzma.open(f, "rt", encoding="utf8") as stream:
            for line in stream:
                name, m, goals, items = json.loads(line)
                v = m["version"]
                if v["release"] != model or v["mode"] != "sweep":
                    continue
                for i, (t, item) in enumerate(zip(m["tasks"], items, strict=True)):
                    k = t["suite"], t["index"], t["state"]
                    assert k not in seen
                    seen.add(k)
                    p = item[0]
                    if p["status"] != "unconfirmed" or len(p["choice"]) - 1 != len(
                        p["actions"]
                    ):
                        continue
                    a = p["actions"][-1]
                    if "overhead" in a:
                        continue
                    outcome = score(t, item, v, goals[t["bddl_sha256"]])
                    assert not outcome["complete"] and not outcome["verified"]
                    meta = dict(
                        batch=name,
                        row=i,
                        digest=digest([t, item]),
                        initial=k,
                        before=outcome,
                        action=a,
                        wanted=len(goals[t["bddl_sha256"]]),
                    )
                    yield meta, t, item
    assert seen == {
        (s, i, k)
        for s, ids in (("libero_object", range(10)), ("libero_10", (0, 1, 7)))
        for i in ids
        for k in range(50)
    }


def simulate(t, item):
    sys.path[:0] = [
        str(ROOT / p)
        for p in (
            "src",
            "scripts/rua_transfer",
            "scripts/rua_viewpoint",
            "scripts/rua_compact",
            "scripts/rua_stream",
        )
    ]
    from rig import equipped
    from sensing import measure
    from dataclasses import replace
    from rua_witness import coverage, reconsider

    p, tr, judge = item
    a = p["actions"][-1]
    assert a["after"]["step"] == len(tr["controls"])
    offset = a["step"]
    shots = {}
    with TemporaryDirectory() as temp:
        with equipped(Path(temp), t) as e:
            cursor = 0
            for step in range(10, len(tr["controls"]) + 1):
                if step > 10:
                    f = tr["controls"][step - 1]
                    e.advance(f["action"], f["phase"])
                if step == offset:
                    e.photo("look")
                    control = dict(
                        wrist=e.photo("source_wrist"), oblique=e.photo("right")
                    )
                while (
                    cursor < len(tr["frames"]) and tr["frames"][cursor]["step"] == step
                ):
                    frame = tr["frames"][cursor]
                    reason = frame["reason"]
                    got = e.photo(reason)
                    assert got.fingerprint == frame["fingerprint"]
                    if step >= offset:
                        shots[reason] = got
                    cursor += 1
            assert cursor == len(tr["frames"]) and e.trace == tr["controls"]
            assert e.privileged == judge["native_trace"]
            n = len(p["actions"]) * 2
            before, after = measure(shots["recheck"], n), measure(shots["after"], n + 1)
            assert before.describe() == a["before"] and after.describe() == a["after"]
            src, dst = [before.patches[k] for k in a["refs"]]

            # Both alternatives see the same final step. Use the original
            # foreground test on a pre-pickup image as a negative control.
            def side(reason):
                assert reason == "source_wrist"
                e.photo("look")
                return e.photo("right")

            results = {}
            for name, read_next in (("wrist", e.photo), ("oblique", side)):
                answer = reconsider(
                    before,
                    after,
                    src,
                    dst,
                    shots["empty_wrist"],
                    shots["released_wrist"],
                    read_next,
                )
                assert answer["front"] == a["evidence"]
                negative = control[name]
                assert negative.step == offset
                answer["still_present"] = dict(
                    step=negative.step,
                    fingerprint=negative.fingerprint,
                    **coverage(before, replace(before, frame=negative), src),
                )
                results[name] = answer
            assert e.trace == tr["controls"] and e.privileged == judge["native_trace"]
            return results


def review(meta, r):
    e, a, b = r["front"], meta["action"], meta["before"]
    assert e == a["evidence"] and not e["supported"]
    c = r["counts"]
    assert 0 <= c["high"] + c["support"] <= c["total"]
    take = (
        "source_cleared" in e
        and not e["source_cleared"]
        and e["source_footprint_pixels"] == c["total"]
        and e["visible_support_pixels"] == c["support"]
        and e.get("matched_wrist_cells", 0) >= 40
        and e.get("raised_cells", 0) >= 14
        and c["high"] >= 20
        and c["support"] >= 20
        and c["high"] + c["support"] == c["total"]
    )
    assert take == ("alternate" in r)
    accepted = False
    if take:
        assert r["step"] == a["after"]["step"] == b["steps"]
        assert len(bytes.fromhex(r["fingerprint"])) == 32
        w = r["alternate"]
        assert all(w[k] == e[k] for k in ("raised_cells", "matched_wrist_cells"))
        accepted = (
            w["visible_support_pixels"] >= 20
            and w["visible_support_pixels"] > 0.7 * w["source_footprint_pixels"]
        )
        assert w["supported"] == w["source_cleared"] == accepted
    assert accepted == r["accepted"]
    passed = bool(
        accepted
        and b["stable"]
        and not b["wrong_motion"]
        and b["moved"] == meta["wanted"] == b["transferred"]
    )
    return dict(
        queried=take, local=accepted, strict=passed, false=accepted and not b["native"]
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    docs = ROOT / "docs/agent-rua"
    ap.add_argument("--viewpoint", type=Path, default=docs / "viewpoint")
    ap.add_argument("--coverage", type=Path, default=docs / "coverage")
    ap.add_argument("--out", type=Path, default=docs / "coverage")
    ap.add_argument("--model", choices=MODELS, nargs="+", required=True)
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("--create", action="store_true")
    a = ap.parse_args()
    for model in a.model:
        path = a.out / ("evidence-" + model + ".json")
        if a.create and path.exists():
            raise FileExistsError(path)
        prior = {} if a.create else read(path)
        runs = []
        origin = {
            f.name: fingerprint(f)
            for f in (Path(__file__), ROOT / "scripts/rua_witness.py")
        }
        for i, (meta, t, item) in enumerate(select(a.viewpoint, a.coverage, model)):
            r = (
                simulate(t, item)
                if a.create or a.simulate
                else prior["cases"][i]["evidence"]
            )
            assert set(r) == {"oblique", "wrist"}
            assert r["wrist"]["front"] == r["oblique"]["front"]
            assert r["wrist"]["counts"] == r["oblique"]["counts"]
            flag = {}
            for lens, answer in r.items():
                flags = review(meta, answer)
                control = answer["still_present"]
                assert control["step"] == meta["action"]["step"]
                assert 0 <= control["support"] + control["high"] <= control["total"]
                assert len(bytes.fromhex(control["fingerprint"])) == 32
                flags["control_clear"] = (
                    control["support"] >= 20
                    and control["support"] > 0.7 * control["total"]
                )
                flag[lens] = flags
            print(model, i, meta["initial"], flag, flush=True)
            runs.append(
                dict(
                    batch=meta["batch"],
                    row=meta["row"],
                    source=meta["digest"],
                    evidence=r,
                    flags=flag,
                )
            )
        result = dict(
            sources=origin,
            model=model,
            cases=runs,
            summary={
                lens: {
                    k: sum(r["flags"][lens][k] for r in runs)
                    for k in ("queried", "local", "strict", "false", "control_clear")
                }
                for lens in ("wrist", "oblique")
            },
        )
        if a.create:
            with path.open("x") as f:
                json.dump(result, f, indent=2, allow_nan=False)
                f.write("\n")
        assert result == read(path)
        print(model, len(runs), result["summary"])


if __name__ == "__main__":
    main()
