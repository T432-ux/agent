"""Paced live simulation or deterministic replay at measured request boundaries."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from time import monotonic_ns, sleep
import argparse
import json
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "rua_stream")]
from rua_slide.experiment import cv2, manifest as fixed  # noqa: E402
from rua_slide.policy import fingerprint  # noqa: E402
from rua_moving.fixture import Moving, cases  # noqa: E402
from rua_moving.policy import program, MODES, MAX_PLANS  # noqa: E402
from rua_runs import store, begin  # noqa: E402

PERIOD = 50_000_000


def manifest(split):
    version = fixed("dev")["version"]
    version["sources"].update(
        {
            str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
            for p in sorted(HERE.glob("*.py"))
        }
    )
    version.update(
        max_plans=MAX_PLANS,
        period_ns=PERIOD,
        stale_mm=8,
        stale_deg=8,
        decisions="Check the reference until descent. Preserve every interruption, no time removed for preview or cancellation.",
    )
    return json.loads(
        json.dumps(
            dict(split=split, version=version, cases=list(cases(split)), modes=MODES)
        )
    )


def run(c, mode, *, prior=None, pace=True):
    records = []
    with Moving(c) as w, ThreadPoolExecutor(1) as pool:
        initial = dict(object=w.state(), hand=w.read().tolist())
        arrivals = None if prior is None else [v["due"] for v in prior["plans"]]
        w.view()
        start = monotonic_ns()
        rows = []
        while True:
            before = monotonic_ns()
            image = w.view()
            shot = fingerprint(image)
            exposed = monotonic_ns()
            try:
                if not rows:
                    task = program(
                        mode, image, w.read(), pool.submit, records, arrivals=arrivals
                    )
                    q, phase, check = next(task)
                else:
                    q, phase, check = task.send(image)
            except StopIteration as finished:
                result = finished.value
                break
            command = monotonic_ns()
            lo, hi = w.advance(q)
            rows.append(
                dict(
                    tick=w.clock - 1,
                    phase=phase,
                    action=q.tolist(),
                    view=shot,
                    check=check,
                    bottom=lo,
                    top=hi,
                    object=w.state(),
                    hand=w.read().tolist(),
                    before=before,
                    exposed=exposed,
                    command=command,
                    finished=monotonic_ns(),
                )
            )
            if prior is None and pace:
                left = (before + PERIOD - monotonic_ns()) * 1e-9
                if left > 0:
                    sleep(left)
        return dict(
            initial=initial,
            mode=mode,
            plans=records,
            rows=rows,
            result=result,
            started=start,
            ended=monotonic_ns(),
        )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--split", choices=("dev", "new"))
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    cv2.setNumThreads(1)
    if a.register:
        store(
            a.out,
            dict(
                date=datetime.now(timezone.utc).isoformat(),
                batches={s: manifest(s) for s in ("dev", "new")},
            ),
        )
        return
    if not a.split or not a.protocol:
        ap.error("Need a registered set")
    m = json.loads(a.protocol.read_bytes())["batches"][a.split]
    if m != manifest(a.split):
        raise ValueError("Registration changed")
    first = begin(a.out, m, a.resume)
    for i, c in enumerate(m["cases"][first:], first):
        d = a.out / f"{i:03}"
        d.mkdir()
        group = []
        for mode in MODES if i % 2 == 0 else MODES[::-1]:
            if manifest(a.split) != m:
                raise ValueError("Study changed")
            record = run(c, mode)
            group.append(record)
            p = record["plans"]
            print(
                i,
                c["name"],
                mode,
                record["result"],
                "revoked",
                sum(v["revoke"] is not None for v in p),
                flush=True,
            )
        if manifest(a.split) != m:
            raise ValueError("Source changed")
        store(d / "record.json", group)


if __name__ == "__main__":
    main()
