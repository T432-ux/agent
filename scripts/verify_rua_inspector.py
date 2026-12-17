"""Audit the blinded end-state check after independent physical execution."""

import argparse
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
import lzma
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from rua_inspector import experiment as job
import verify_rua_unified as parent
from rua_runs import restarts, store
from verify_rua_transfer import ROOT, read, digest, fingerprint

if not __debug__:
    raise RuntimeError("Enable Python assertions")

REPORT = ROOT / "docs/agent-rua/unified/inspector"
ARCHIVE = "reviews.jsonl.xz"


def verdict(answer, r, start):
    """The reviewer can withdraw a local claim. It cannot turn a failure into a win."""
    assert answer in ("Y", "N", "X")
    claim = bool(r["confirmed"] and not start)
    actual = r["initially"] if start else r["native"]
    passed = answer == "Y"
    return dict(
        answer=answer,
        native=actual,
        supported=passed,
        claimed=claim,
        local_error=claim and not actual,
        confirmed_error=claim and passed and not actual,
        false_positive=passed and not actual,
        caught=claim and not actual and not passed,
        explicit=claim and not actual and answer == "N",
        eligible=r["complete"] and not start,
        retained=passed and r["complete"] and not start,
        lost=not passed and r["complete"] and not start,
        rejected_true=not passed and actual,
        alerted_unsafe=not passed and r["wrong_motion"] and not start,
    )


def total(items):
    assert items
    fields = (
        "native",
        "supported",
        "claimed",
        "local_error",
        "confirmed_error",
        "false_positive",
        "caught",
        "explicit",
        "eligible",
        "retained",
        "lost",
        "rejected_true",
        "alerted_unsafe",
    )
    counts = {k: sum(v[k] for v in items) for k in fields}
    assert (
        counts["claimed"]
        >= counts["local_error"]
        == counts["confirmed_error"] + counts["caught"]
    )
    assert counts["eligible"] == counts["retained"] + counts["lost"]
    return dict(
        n=len(items),
        **counts,
        answers=dict(Counter(r["answer"] for r in items)),
        latency_ms=parent.stats(r["ms"] for r in items),
    )


def pack(d, study, raw):
    out = d / ARCHIVE
    with lzma.open(out, "xt", encoding="utf8", preset=4) as stream:
        for name in study["batches"]:
            assert re.fullmatch("[a-z0-9-]+", name)
            folder = raw / name
            assert restarts(folder) == study["restarts"].get(name, [])
            m = read(folder / "manifest.json")
            rs = [
                read(folder / f"{i:03}" / "record.json") for i in range(len(m["cases"]))
            ]
            data = json.dumps(
                [name, m, rs],
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
            assert "/home/" not in data
            stream.write(data + "\n")
    out.with_suffix(".xz.sha256").write_text(f"{fingerprint(out)}  {out.name}\n")


def get_actor(folder, needed):
    study = read(folder / "study.json")
    assert study["schema"] == "rua-unified-1"
    audit = parent.review(folder, study)
    assert audit == read(folder / "summary.json")
    with lzma.open(folder / parent.ARCHIVE, "rt", encoding="utf8") as stream:
        for batch in study["batches"]:
            line = stream.readline()
            if batch not in needed:
                continue
            name, m, _, records = json.loads(line)
            assert name == batch
            yield name, m, records, audit["batches"][name]["rows"]


def verify_batch(blob, actor, records, rows, sensors=None, simulate=False):
    key, m, answers = blob
    v = m["version"]
    group = v["policy"]
    assert key == v["reviewer"] + "-" + group
    assert v == job.design(v["reviewer"], group) and digest(actor) == m["actor"]
    selected = [i for i, r in enumerate(rows) if r["moved"]]
    assert list(m["shots"]) == [str(i) for i in selected]
    assert m["cases"] == job.schedule(selected)
    by = {k: [] for k in job.STYLES}
    sources = {}
    for condition, reply in zip(m["cases"], answers, strict=True):
        i = condition["i"]
        sources.setdefault(i, []).append((condition["style"], reply))
    for i in selected:
        record, t = records[i], actor["tasks"][i]
        tr = record[1]
        photos = m["shots"][str(i)]
        cadence = job.ticks(tr)
        assert set(photos) in (set(cadence), set(cadence) - {"start_side", "end_side"})
        assert len(photos) >= 4
        for k, f in photos.items():
            assert f["step"] == cadence[k]
            for name in ("photo", "frame"):
                assert re.fullmatch("[a-f0-9]{64}", f[name])
        if simulate:
            from rua_inspector.capture import acquire, grid

            grid.cv2.setNumThreads(1)
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)
                assert photos == acquire(t, tr, folder)
                assert record[2] == read(folder / "judge.json")
                images = job.load(folder, photos)
        elif sensors:
            folder = sensors / group / f"{i:03}"
            info = read(folder / "measure.json")
            assert digest(tr) == info["trace"] and photos == info["photos"]
            assert record[2] == read(folder / "judge.json")
            job.check_source(actor["version"], info, v)
            images = job.load(folder, photos)
        for style, q in sources[i]:
            text = q["decision"]
            duration = None
            missing = style == "views" and "start_side" not in photos
            if missing:
                assert q == dict(picture=None, answer=None, decision="X")
            else:
                reply = q["answer"]
                parent.check_request(reply, reply["sent"], reply["end"], 4)
                assert (
                    re.fullmatch("[a-f0-9]{64}", q["picture"]) and reply["text"] == text
                )
                duration = parent.ms(reply["end"] - reply["sent"])
                if style in ("start", "still"):
                    assert (
                        q["picture"]
                        == photos["first" if style == "start" else "last"]["photo"]
                    )
                if sensors or simulate:
                    request, h = job.packet(t["language"], images, style, v["alias"])
                    body = json.dumps(
                        request, ensure_ascii=False, separators=(",", ":")
                    ).encode()
                    assert (
                        sha256(body).hexdigest() == reply["request_sha256"]
                        and h == q["picture"]
                    )
            by[style].append(
                dict(
                    i=i,
                    suite=t["suite"],
                    index=t["index"],
                    state=t["state"],
                    ms=duration,
                    missing=missing,
                    **verdict(text, rows[i], style == "start"),
                )
            )
    return dict(
        rows=by,
        scores={k: total(r) for k, r in by.items()},
        all_cases=parent.aggregate(rows),
    )


def verify(d, study, source, sensors=None, simulate=()):
    assert study["schema"] == "rua-inspector-1"
    reg = read(d / "protocol.json")
    assert (
        datetime.fromisoformat(reg["when"]).tzinfo
        and digest(reg) == study["registered"]
    )
    names = study["batches"]
    assert names and len(set(names)) == len(names) and set(simulate) <= set(names)
    archive = d / ARCHIVE
    assert archive.with_suffix(".xz.sha256").read_text().split() == [
        fingerprint(archive),
        archive.name,
    ]
    requests = {}
    with lzma.open(archive, "rt", encoding="utf8") as f:
        for name in names:
            a = json.loads(f.readline())
            assert name == a[0] and a[1]["version"] == reg["groups"][name]
            parent.check_restart(a[2], study["restarts"].get(name, []))
            requests.setdefault(a[1]["version"]["policy"], []).append(a)
        assert not f.read(1)
    batches = {}
    for group, m, records, rows in get_actor(source, requests):
        for a in requests[group]:
            name = a[0]
            batches[name] = verify_batch(a, m, records, rows, sensors, name in simulate)
    assert set(batches) == set(names)
    return dict(study=digest(study), batches=batches)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, default=parent.REPORT)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--sensors", type=Path)
    ap.add_argument("--simulate", nargs="*")
    a = ap.parse_args()
    study = read(a.report / "study.json")
    if a.pack_root:
        pack(a.report, study, a.pack_root)
    selected = () if a.simulate is None else a.simulate or study["batches"]
    out = verify(a.report, study, a.source, a.sensors, selected)
    if a.pack_root:
        store(a.report / "summary.json", out)
    assert read(a.report / "summary.json") == out
    for k, b in out["batches"].items():
        for style, total_row in b["scores"].items():
            print(
                k,
                style,
                [
                    total_row[t]
                    for t in (
                        "n",
                        "eligible",
                        "lost",
                        "local_error",
                        "caught",
                        "explicit",
                        "false_positive",
                    )
                ],
            )


if __name__ == "__main__":
    main()
