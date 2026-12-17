"""Rebuild the original score and the conditional continuation separately."""

import argparse
import json
import lzma
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

import verify_rua_compact as compact
from verify_rua_compact import read, digest, ROOT, fingerprint, score, aggregate
from verify_rua_coverage import write_new
from verify_rua_stream import check_restart, stats, ms
from rua_revision import checkpoint
from rua_runs import restarts

REPORT = ROOT / "docs/agent-rua/receiver"
VIEW = REPORT.parent / "viewpoint"
COVER = REPORT.parent / "coverage"


def should_ask(p):
    if p["status"] != "Refusal" or p["reason"] != "Insufficient measured opening":
        return False, []
    if len(p["actions"]) != 1 or not p["choice"] or len(p["choice"]) != 2:
        return False, []
    (a,) = p["actions"]
    if a["dispatched"] is not None or a["marks"] or a["step"] != 10 + len(p["holds"]):
        return False, []
    src, old = p["choice"]
    widths = {v["ref"]: v["span_mm"][1] for v in p["initial"]["objects"]}
    return True, [
        k for k, x in widths.items() if k not in (src, old) and x - widths[src] >= 16
    ]


def original(refs, version, view, coverage):
    """Account for all public opening refusals, including those in earlier runs."""
    found, seen = [], set()
    for root in (view, coverage / version["release"]):
        path = root / compact.ARCHIVE
        assert (
            fingerprint(path) == path.with_suffix(".xz.sha256").read_text().split()[0]
        )
        with lzma.open(path, "rt", encoding="utf8") as f:
            for line in f:
                batch, m, _, rs = json.loads(line)
                if m["version"] != version:
                    continue
                for i, (t, (p, tr, _)) in enumerate(zip(m["tasks"], rs, strict=True)):
                    if t["suite"] != "libero_object":
                        continue
                    k = t["index"], t["state"]
                    assert k not in seen
                    seen.add(k)
                    if should_ask(p)[0]:
                        found.append(
                            (k, dict(batch=batch, index=i, digest=digest([t, p, tr])))
                        )
    assert seen == {(i, k) for i in range(10) for k in range(50)}
    assert refs == [v for _, v in sorted(found)]


def prefix(item):
    record, tr, judge = item
    size = record["cut"]
    i, n = size["steps"], size["photos"]
    assert 10 <= i <= len(tr["controls"]) and 2 <= n <= len(tr["frames"])
    return [
        record["first"],
        dict(frames=tr["frames"][:n], controls=tr["controls"][:i]),
        dict(identity=judge["identity"], native_trace=judge["native_trace"][: i + 1]),
    ]


def combined(record):
    # A score view of the single action phase. Preserve both sets of observed
    # idle controls, including the re-played ones, in the same step budget.
    first = record["first"]
    start = record["restored"] or first
    edit = record["edit"]
    assert start["end"] <= edit["begin"] <= edit["submitted"]
    assert len(start["holds"]) == len(first["holds"])
    assert (
        edit["initial"] == first["initial"]
        and edit["instruction"] == first["instruction"]
    )
    (q,) = edit["requests"]
    assert q["image_sha256"] == first["requests"][0]["image_sha256"]
    assert edit["submitted"] <= q["sent"] <= q["first"] <= q["end"] <= edit["answer"]
    assert q["request_sha256"] != first["requests"][0]["request_sha256"]
    for i, (a, b) in enumerate(edit["holds"], 1):
        assert edit["submitted"] + i * 50_000_000 <= a <= b <= edit["answer"]
    return edit | dict(
        begin=start["begin"],
        submitted=start["submitted"],
        holds=start["holds"] + edit["holds"],
    )


def review(t, item, version, pred, ref=None):
    rec, trace, judge = item
    p, base_trace, base_judge = prefix(item)
    prior = score(t, [p, base_trace, base_judge], version, pred)
    ok, choices = should_ask(p)
    if ref:
        assert ok and rec["restored"]
        assert ref["digest"] == digest([t, p, base_trace])
    else:
        assert rec["restored"] is None
    change = rec["edit"]
    assert bool(change) == bool(ok and choices)
    after = prior.copy()
    if change:
        assert [f["reason"] for f in base_trace["frames"]] == [
            "look",
            "detail",
            "right",
            "recheck",
        ]
        active = combined(rec)
        choice = active["choice"]
        assert choice is None or (
            len(choice) == 2 and choice[0] == p["choice"][0] and choice[1] in choices
        )
        after = score(t, [active, trace, judge], version, pred)
        for k in ("requests", "input_tokens", "output_tokens"):
            after[k] += prior[k]
        after["turn_ms"] = prior["turn_ms"] + after["turn_ms"]
        if ref:
            # No original token generation on this clock.
            for k in ("capture_to_action_ms", "capture_ms", "decide_ms", "elapsed_ms"):
                after[k] = None
    else:
        assert trace == base_trace and judge == base_judge
    offline = rec["offline"]
    assert set(offline) == ({"receiver", "pickup"} if ref and change else set())
    rejected = {}
    if offline:
        a, b = p["instruction"].split(" and place it in ")
        assert (
            offline["receiver"]["instruction"]
            == a + " and place it in the blue ceramic vase with a golden handle"
        )
        assert (
            offline["pickup"]["instruction"]
            == "pick up the purple toothbrush and place it in " + b
        )
        for role, q in offline.items():
            result = q["response"]
            assert change["end"] <= result["sent"] <= result["first"] <= result["end"]
            assert result["input_tokens"] > 0 and 0 < result["output_tokens"] <= 24
            assert re.fullmatch(r"[a-f0-9]{64}", result["request_sha256"])
            assert result["text"] in {"X"} | {p["choice"][0] + ">" + k for k in choices}
            rejected[role] = result["text"] == "X"
    return dict(
        before=prior,
        after=after,
        rejected=rejected,
        allowed=choices,
        edited=bool(change),
        extra_ms=ms(change["end"] - change["begin"]) if change else None,
        query_ms=ms(change["answer"] - change["submitted"]) if change else None,
    )


def replay(t, item, v):
    rec, trace, judge = item
    p = rec["first"]
    if not rec["edit"]:
        compact.replay(t, (p, trace, judge), v)
        return
    # Replay the original pixels, prompt, whole action sequence and final
    # wrist/overhead evidence. Check the new query separately at the actual cut.
    edit = rec["edit"]
    compact.replay(t, (p | {"actions": edit["actions"]}, trace, judge), v)
    sys.path.insert(0, str(ROOT / "scripts/rua_repair"))
    from study_receiver import panel, restore, negatives
    from receiver import Paired, measure, reask, confirm, digest as wire

    _, cut, _ = prefix(item)
    with TemporaryDirectory() as tmp:
        with panel.equipped(Path(tmp), t) as e:
            _, frames, _ = restore(e, (t, None, p, cut))
            first = Paired(**vars(measure(frames[0], 1)), side=frames[2])
            confirm(p, first, measure(frames[3], 2))
            (req,) = edit["requests"]
            tokens = {
                k: req[k]
                for k in (
                    "text",
                    "sent",
                    "first",
                    "end",
                    "input_tokens",
                    "output_tokens",
                    "request_sha256",
                )
            }
            choice, result = reask(p, first, frames[1], v["profile"], lambda *_: tokens)
            assert digest(result) == digest(req) and digest(choice) == digest(
                edit["choice"]
            )
            if rec["offline"]:

                def lookup(params, profile):
                    assert profile == v["profile"]
                    (q,) = [
                        q["response"]
                        for q in rec["offline"].values()
                        if q["response"]["request_sha256"] == wire(params)
                    ]
                    return q

                assert negatives(p, frames, v["profile"], lookup) == rec["offline"]


def pack(raw, out, names, source):
    out.mkdir(parents=True, exist_ok=False)
    locks = {name: read(raw / (name.rsplit("-", 1)[0] + ".json")) for name in names}
    study = dict(
        batches=names, locks=locks, restarts={k: restarts(raw / k) for k in names}
    )
    write_new(out / "study.json", study)
    compact.pack(raw, out, study, source)


def verify(out, view, cover, source=None, simulate=False):
    study = read(out / "study.json")
    path = out / compact.ARCHIVE
    assert fingerprint(path) == path.with_suffix(".xz.sha256").read_text().split()[0]
    results = {}
    with lzma.open(path, "rt", encoding="utf8") as f:
        for name in study["batches"]:
            n, m, goals, records = json.loads(f.readline())
            assert n == name and n not in results
            assert m == study["locks"][n]["manifest"]
            check_restart(records, study["restarts"][name])
            v = m["version"]
            assert v["mode"] == "sweep" and v["server"] == checkpoint.spec(v["release"])
            assert n.startswith(m["split"] + "-" + v["release"] + "-")
            assert all(m["sources"][k] == x for k, x in v["sources"].items())
            for filename, expected in m["sources"].items():
                assert all(s not in ("..", "/") for s in Path(filename).parts)
                assert fingerprint(ROOT / filename) == expected
            if source:
                assert goals == compact.goals(source, m["tasks"])
            refs = m["prior"]
            if m["split"] == "refusals":
                assert refs and len(refs) == len(records)
                original(refs, v, view, cover)
            else:
                assert m["split"] == "transfer" and not refs
                assert [(t["suite"], t["index"], t["state"]) for t in m["tasks"]] == [
                    ("libero_90", i, k) for k in range(1, 11) for i in (46, 47, 51, 52)
                ]
            rows = []
            for i, (t, record) in enumerate(zip(m["tasks"], records, strict=True)):
                rows.append(
                    review(
                        t, record, v, goals[t["bddl_sha256"]], refs[i] if refs else None
                    )
                )
                if simulate:
                    replay(t, record, v)
                    print("Physics", name, i, flush=True)
            edits = [r for r in rows if r["edited"]]
            stats_by_arm = {
                k: aggregate([r[k] for r in rows]) for k in ("before", "after")
            }
            no = {
                k: sum(r["rejected"].get(k, False) for r in rows)
                for k in ("receiver", "pickup")
            }
            results[name] = dict(
                rows=rows,
                **stats_by_arm,
                edited=len(edits),
                probes=sum(bool(r["rejected"]) for r in rows),
                rejections=no,
                query_ms=stats(r["query_ms"] for r in edits),
            )
            print(
                name,
                len(rows),
                [
                    (
                        r["complete"],
                        r["native"],
                        r["wrong_motion"],
                        r["false_confirmation"],
                    )
                    for r in stats_by_arm.values()
                ],
                len(edits),
                no,
            )
        assert not f.read(1)
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--libero-source", type=Path)
    ap.add_argument("--coverage", type=Path, default=COVER)
    ap.add_argument("--viewpoint", type=Path, default=VIEW)
    ap.add_argument("--batches", nargs="+")
    ap.add_argument("--simulate", action="store_true")
    a = ap.parse_args()
    if (a.simulate or a.pack_root) and not a.libero_source:
        ap.error("Supply --libero-source")
    if a.pack_root:
        if not a.batches:
            ap.error("Supply --batches to pack")
        pack(a.pack_root, a.report, a.batches, a.libero_source)
    summary = verify(a.report, a.viewpoint, a.coverage, a.libero_source, a.simulate)
    if a.pack_root:
        write_new(a.report / "summary.json", summary)
    assert summary == read(a.report / "summary.json")


if __name__ == "__main__":
    main()
