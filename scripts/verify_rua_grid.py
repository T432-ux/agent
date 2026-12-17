"""Check a post-hoc support grid on the entire frozen uncertainty set.

--raw uses the original NPZs. --simulate regenerates those frames from
the public controls and exact fixed states. Default verification uses only
the archived measurements. Never replaces the original closed-loop result.
"""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from verify_rua_compact import ROOT, fingerprint, read
from verify_rua_witness import MODELS, select


def lazy_paths():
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


def frames(t, item, raw):
    p, tr, j = item
    start = p["actions"][-1]["step"]
    stop = p["actions"][-1]["after"]["step"]
    assert stop == len(tr["controls"])
    desired = ("recheck", "empty_wrist", "released_wrist", "after")
    saved = {}

    def keep(info, frame):
        assert (
            int(frame.step) == info["step"] and frame.fingerprint == info["fingerprint"]
        )
        if info["reason"] == "after" and info["step"] != stop:
            return
        if info["step"] >= start and info["reason"] in desired:
            assert info["reason"] not in saved
            saved[info["reason"]] = frame

    if raw:
        import numpy as np
        from sensing import Frame

        for f in tr["frames"]:
            if f["step"] < start or f["reason"] not in desired:
                continue
            file = raw / f["name"]
            assert file.resolve().parent == raw.resolve()
            with np.load(file, allow_pickle=False) as blob:
                keep(f, Frame(**(dict(blob) | {"step": int(blob["step"])})))
    else:
        from rig import equipped

        with TemporaryDirectory() as d:
            with equipped(Path(d), t) as e:
                cursor = 0
                for step in range(10, stop + 1):
                    if step > 10:
                        f = tr["controls"][step - 1]
                        e.advance(f["action"], f["phase"])
                    while (
                        cursor < len(tr["frames"])
                        and tr["frames"][cursor]["step"] == step
                    ):
                        f = tr["frames"][cursor]
                        keep(f, e.photo(f["reason"]))
                        cursor += 1
                assert cursor == len(tr["frames"])
                assert e.trace == tr["controls"] and e.privileged == j["native_trace"]
    assert tuple(saved) == desired
    assert saved["recheck"].step == start and saved["after"].step == stop
    return saved


def collect(t, item, raw):
    lazy_paths()
    from sensing import measure
    from rua_support_grid import witness

    saved = frames(t, item, raw)
    n = 2 * len(item[0]["actions"])
    a = item[0]["actions"][-1]
    before = measure(saved["recheck"], n)
    after = measure(saved["after"], n + 1)
    assert before.describe() == a["before"] and after.describe() == a["after"]
    src, dest = [before.patches[k] for k in a["refs"]]
    return witness(
        before, after, src, dest, saved["empty_wrist"], saved["released_wrist"]
    )


def empty(c):
    return (
        c["cells"] >= 20
        and c["support"] == c["cells"]
        and c["occupied"] == c["below"] == 0
    )


def review(meta, r):
    a = meta["action"]
    e, c = r["original"], r["pixels"]
    assert a["evidence"] == e and not e["supported"]
    first, last = r["start"], r["end"]
    assert first["step"] == a["step"] < last["step"] == a["after"]["step"]
    assert first["cells"] == last["cells"] > 0
    for row in (first, last):
        assert set(row) == {"cells", "support", "high", "below", "occupied", "step"}
        assert all(
            type(v) is int and 0 <= v <= row["cells"]
            for k, v in row.items()
            if k != "step"
        )
    assert 0 <= c["support"] + c["high"] <= c["total"]
    assert last["support"] <= c["support"] and last["high"] <= c["high"]
    q = (
        e.get("source_cleared") is False
        and e["matched_wrist_cells"] >= 40
        and e["raised_cells"] >= 14
        and c["support"] == e["visible_support_pixels"] >= 20
        and c["high"] >= 20
        and c["high"] + c["support"] == c["total"] == e["source_footprint_pixels"]
    )
    ok = q and first["occupied"] >= 20 and not empty(first) and empty(last)
    assert r["extra"] == ok
    b = meta["before"]
    return dict(
        eligible=q,
        confirmed=ok,
        control_clear=empty(first),
        strict=ok
        and b["stable"]
        and not b["wrong_motion"]
        and b["moved"] == meta["wanted"] == b["transferred"],
        false=ok and not b["native"],
    )


def put(path, record, create):
    if create:
        with path.open("x") as f:
            json.dump(record, f, indent=2, allow_nan=False)
            f.write("\n")
    assert read(path) == record


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    docs = ROOT / "docs/agent-rua"
    ap.add_argument("--viewpoint", type=Path, default=docs / "viewpoint")
    ap.add_argument("--coverage", type=Path, default=docs / "coverage")
    ap.add_argument("--model", choices=MODELS, nargs="+", required=True)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument(
        "--raw", type=Path, help="Directory containing viewpoint and coverage"
    )
    mode.add_argument("--simulate", action="store_true")
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--create", action="store_true")
    a = ap.parse_args()
    sources = {
        str(f.relative_to(ROOT)): fingerprint(f)
        for f in [
            Path(__file__).resolve(),
            ROOT / "scripts/rua_support_grid.py",
            ROOT / "scripts/rua_witness.py",
            ROOT / "scripts/rua_transfer/sensing.py",
            ROOT / "scripts/verify_rua_witness.py",
        ]
    }
    lock = a.coverage / "grid-plan.json"
    plan = dict(
        sources=sources,
        development="27b",
        followup=["4b", "fast"],
        criterion="all unconfirmed final deposits across 650 fixed starts per release",
    )
    put(lock, plan, a.register)
    for model in a.model:
        path = a.coverage / ("grid-" + model + ".json")
        if a.create and (path.exists() or not (a.raw or a.simulate)):
            raise ValueError("Require new file and raw or simulated measurements")
        prior = None if a.create else read(path)
        rows = []
        for i, (m, t, item) in enumerate(select(a.viewpoint, a.coverage, model)):
            if a.raw or a.simulate:
                src = None
                if a.raw:
                    folder = "coverage" if m["batch"].startswith(model) else "viewpoint"
                    src = a.raw / folder / m["batch"] / f"{m['row']:03}"
                r = collect(t, item, src)
            else:
                r = prior["cases"][i]["result"]
            flags = review(m, r)
            rows.append(
                dict(
                    batch=m["batch"],
                    row=m["row"],
                    source=m["digest"],
                    result=r,
                    flags=flags,
                )
            )
        totals = {
            k: sum(row["flags"][k] for row in rows)
            for k in ("eligible", "confirmed", "control_clear", "strict", "false")
        }
        result = dict(model=model, plan=fingerprint(lock), cases=rows, summary=totals)
        put(path, result, a.create)
        print(model, len(rows), totals, flush=True)


if __name__ == "__main__":
    main()
