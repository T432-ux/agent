"""Paired verification of a separately registered LIBERO-Spatial follow-up."""

import argparse
from collections import Counter
import json
import lzma
from pathlib import Path
from types import SimpleNamespace

from rua_distances import (
    MODES,
    PANELS,
    distances,
    fingerprint as extra,
    manifest,
    name,
    packet,
)
from rua_runs import restarts
from rua_revision import checkpoint
from verify_rua_rim import (
    ARCHIVE,
    ROOT,
    aggregate,
    digest,
    fingerprint,
    pack,
    predicates,
    read,
    replay,
    score,
)
from verify_rua_stream import check_restart


def groups(model):
    return [name(model, "distances", "dev")] + [
        name(model, mode, s) for mode in MODES for s in PANELS
    ]


def verify(folder, source=None, simulate=False):
    lock = read(folder / "protocol.json")
    model = lock["model"]
    study = read(folder / "study.json")
    assert study["batches"] == groups(model)
    assert set(lock["groups"]) == set(study["batches"][1:])
    assert study["protocol"] == digest(lock)
    path = folder / ARCHIVE
    assert path.with_suffix(".xz.sha256").read_text().split()[0] == fingerprint(path)
    out = {k: [] for k in (*MODES, "dev")}
    frames = {}
    common = None
    if simulate:
        import vessels  # noqa: F401
        import cv2

        cv2.setNumThreads(1)
    with lzma.open(path, "rt", encoding="utf8") as f:
        for expected in study["batches"]:
            batch, m, goals, rs = json.loads(f.readline(128 << 20))
            assert batch == expected
            check_restart(rs, study["restarts"].get(batch, []))
            v = m["version"]
            s, mode = m["split"], v["mode"]
            assert name(model, mode, s) == expected
            if s == "dev":
                states = [0]
                assert mode == "distances"
            else:
                assert s in PANELS and digest(m) == lock["groups"][expected]
                k = int(s[-2:])
                states = range(k, k + 5)
            assert [(t["index"], t["state"]) for t in m["tasks"]] == [
                (i, j) for j in states for i in range(10)
            ]
            assert v["release"] == model and v["server"] == checkpoint.spec(model)
            assert v["profile"] == checkpoint.profile(model)
            assert (v["hz"], v["horizon"], v["max_tokens"], v["settle"]) == (
                20,
                300,
                6,
                10,
            )
            assert extra().items() <= v["sources"].items()
            for rel, key in v["sources"].items():
                assert not Path(rel).is_absolute() and ".." not in Path(rel).parts
                assert fingerprint(ROOT / rel) == key
            shared = {k: v[k] for k in v if k != "mode"}
            if common is None:
                common = shared
            assert shared == common
            if source:
                assert goals == predicates(source, m["tasks"])
            if simulate:
                assert manifest(model, mode, s) == m
            for t, data in zip(m["tasks"], rs, strict=True):
                p, tr, _ = data
                row = score(t, data, goals[t["bddl_sha256"]])
                q = next(iter(p["requests"]), None)
                if q:
                    surfaces = {
                        k: SimpleNamespace(xy=item["xy"])
                        for k, item in p["initial"]["items"].items()
                    }
                    assert q["notes"][1:] == (
                        [distances(surfaces)] if mode == "distances" else []
                    )
                if s != "dev":
                    key = t["index"], t["state"]
                    fixed = [
                        t,
                        tr["frames"][0],
                        tr["controls"][:10],
                        p["initial"],
                        q and q["image_sha256"],
                        q and q["notes"][0],
                    ]
                    assert frames.setdefault(key, fixed) == fixed
                if simulate:
                    replay(t, data, v, build_packet=packet)
                out[mode if s != "dev" else "dev"].append(row)
        assert not f.read(1)
    assert len(frames) == 100
    difference = []
    for a, b in zip(out["metric"], out["distances"], strict=True):
        assert (a["index"], a["state"]) == (b["index"], b["state"])
        if a["choice"] != b["choice"] or a["complete"] != b["complete"]:
            difference.append(
                [
                    a["index"],
                    a["state"],
                    a["choice"],
                    b["choice"],
                    a["complete"],
                    b["complete"],
                ]
            )
    paired = {
        key: dict(
            Counter(
                f"{int(a[key])}{int(b[key])}"
                for a, b in zip(out["metric"], out["distances"], strict=True)
            )
        )
        for key in ("native", "complete", "wrong_motion", "false_confirmation")
    }
    return dict(
        study=digest(study),
        rows=out,
        summary={k: aggregate(v) for k, v in out.items()},
        paired=paired,
        difference=difference,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=ROOT / "docs/agent-rua/distances")
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--libero-source", type=Path)
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("--model", choices=checkpoint.PROFILES, default="4b")
    a = ap.parse_args()
    folder = a.report
    if a.pack_root:
        raw = a.pack_root
        assert a.libero_source
        folder.mkdir(parents=True)
        lock = raw / ("lock-" + a.model + ".json")
        (folder / "protocol.json").write_bytes(lock.read_bytes())
        batches = groups(a.model)
        study = dict(
            batches=batches,
            protocol=digest(read(lock)),
            more_folder=".",
            restarts={n: r for n in batches if (r := restarts(raw / n))},
        )
        (folder / "study.json").write_text(json.dumps(study, indent=2) + "\n")
        pack(raw, folder, a.libero_source, study)
    summary = verify(folder, a.libero_source, a.simulate)
    path = folder / "summary.json"
    if a.pack_root:
        with path.open("x") as stream:
            json.dump(summary, stream, indent=2, allow_nan=False)
            stream.write("\n")
    assert summary == read(path)
    print("Verified 100 matched inputs and 10 development episodes.", summary["paired"])


if __name__ == "__main__":
    main()
