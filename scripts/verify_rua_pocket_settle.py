"""Post-hoc judge-only explanation for the single LIBERO-10 development case."""

import argparse
import json
import lzma
from pathlib import Path
from tempfile import TemporaryDirectory

import verify_rua_pockets as test
from rua_runs import store
from verify_rua_transfer import digest, read

SITE = "desk_caddy_1_back_contain_region"
OBJECT = "black_book_1_pos"
EXTRA = 50


def replay(item):
    import numpy as np
    from rua_unified import evaluate as grid

    public, trace, judge = item
    task = judge["identity"]
    assert (task["suite"], task["index"], task["state"]) == ("libero_10", 5, 0)
    controls = trace["controls"]
    with TemporaryDirectory() as temp, grid.trial(Path(temp), task) as sim:
        # Replay completed controls only. This evaluator is never imported by the agent.
        for u in controls[10:]:
            sim.advance(u["action"], u["phase"])
        assert sim.trace == controls
        assert sim.privileged == judge["native_trace"]
        env = sim._env.env
        box = env.object_sites_dict[SITE]
        snapshots = []

        def margin():
            pos = env.sim.data.get_site_xpos(SITE).copy()
            rotation = env.sim.data.get_site_xmat(SITE)
            size = np.abs(rotation @ box.size)
            point = np.asarray(sim.privileged[-1]["poses"][OBJECT])
            # Mirror LIBERO's actual SiteObject.in_box tolerance, then call it too.
            lower = pos - size - [0, 0, 0.01]
            upper = pos + size
            gaps = 1000 * np.minimum(upper - point, point - lower)
            inside = bool(box.in_box(pos, rotation, point))
            assert bool(np.min(gaps) > 0) == inside == sim.privileged[-1]["native"]
            snapshots.append(
                dict(
                    step=len(sim.trace),
                    lower=lower.tolist(),
                    upper=upper.tolist(),
                    center=point.tolist(),
                    clearance_mm=gaps.tolist(),
                    inside=inside,
                )
            )

        margin()
        for _ in range(EXTRA):
            sim.advance([0.0] * 6 + [-1.0], "settle_audit")
            margin()
        return dict(
            original=digest(item),
            status=public["status"],
            positive_steps=[s["step"] for s in judge["native_trace"] if s["native"]],
            initial=snapshots[0],
            settled=snapshots[-1],
            positives_after=sum(s["inside"] for s in snapshots[1:]),
            appended=digest(sim.privileged[-EXTRA:]),
        )


def audit(report, live, write):
    target = report / "settle.json"
    saved = {} if write else read(target)
    out = {}
    with lzma.open(report / test.base.ARCHIVE, "rt", encoding="utf8") as f:
        for line in f:
            name, m, _, rows = json.loads(line)
            if not name.endswith("-dev"):
                continue
            assert len(m["tasks"]) == len(rows) == 1 and name not in out
            item = rows[0]
            q = replay(item) if live else saved[name]
            public, trace, judge = item
            assert q["original"] == digest(item) and q["status"] == public["status"]
            assert q["positive_steps"] == [
                s["step"] for s in judge["native_trace"] if s["native"]
            ]
            assert q["initial"]["center"] == judge["native_trace"][-1]["poses"][OBJECT]
            assert q["initial"]["inside"] == judge["native_trace"][-1]["native"]
            assert 0 <= q["positives_after"] <= EXTRA
            for i, key in ((0, "initial"), (EXTRA, "settled")):
                z = q[key]
                assert z["step"] == len(trace["controls"]) + i
                gaps = [
                    1000 * min(b - a, c - b)
                    for a, b, c in zip(z["lower"], z["center"], z["upper"], strict=True)
                ]
                assert len(gaps) == 3 and gaps == z["clearance_mm"]
                assert (min(gaps) > 0) == z["inside"]
            out[name] = q
    assert set(out) == {
        f"{model}-{menu}-dev"
        for model in ("27b", "4b", "fast")
        for menu in ("labels", "buttons")
    }
    if write:
        store(target, out)
    assert read(target) == out
    for name, q in out.items():
        print(
            name,
            len(q["positive_steps"]),
            q["positives_after"],
            [round(v, 4) for v in q["settled"]["clearance_mm"]],
        )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=test.REPORT)
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    if a.write and not a.simulate:
        ap.error("Writing requires simulation")
    assert test.verify(a.report, read(a.report / "study.json")) == read(
        a.report / "summary.json"
    )
    audit(a.report, a.simulate, a.write)
