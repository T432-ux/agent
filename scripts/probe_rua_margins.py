"""Re-evaluate paired wrist boundaries on fixed images without running a simulator."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from probe_rua_inhand import DEV, TRANSFER, encode, load as old
from rua_inhand.witness import aperture
from rua_margins.profile import observe
from verify_rua_stage6 import REPORT, load


def measure(folder, row, binding, prior=None, *, empty=False):
    side = binding["side"]
    name = f"cam_{side}_wrist"
    with np.load(folder / f"rgb-{row['tick']:04d}.npz", allow_pickle=False) as frames:
        image = frames[name]
    assert row["saved"] and sha256(image.tobytes()).hexdigest() == row["images"][name]
    obs = dict(state=row["state"], vision={name: dict(color=image)})
    stub = SimpleNamespace(
        arm=SimpleNamespace(side=side), source=SimpleNamespace(**binding["source"])
    )
    edges, status = observe(obs, stub, prior)
    gap = round(aperture(row["state"], side) - binding["clamp"], 6)
    if not empty and abs(gap) > 0.15:
        status = "aperture"
    return edges, dict(
        tick=row["tick"],
        side=side,
        opening_error=gap,
        status=status,
        upper=edges[0].y if edges else None,
        lower=edges[1].y if edges else None,
        upper_slope=edges[0].slope if edges else None,
        lower_slope=edges[1].slope if edges else None,
    )


def samples(root):
    for tag in ("sense-stack-27b", "sense-patterns-27b", "sense-clutter-27b"):
        data, results = load(tag)
        base = root / tag
        if "resumed" in data and (root / ("resumed-" + tag)).exists():
            base = root / ("resumed-" + tag) / tag
        for i, (rows, r) in enumerate(zip(data["policy"], results, strict=True)):
            folder = base / f"{i:03d}"
            binding = prior = above = None
            for row in rows:
                for e in row["events"]:
                    if e["event"] == "bind":
                        binding = e
                        prior = above = None
                    if e["event"] == "arrive" and e["phase"] == "approach":
                        above = row
                    if e["event"] != "ridge":
                        continue
                    assert binding["side"] == e["side"]
                    found, obs = measure(folder, row, binding, prior)
                    yield dict(
                        group=tag,
                        layout=r["layout"],
                        phase=e["stage"],
                        previous=e["status"],
                        **obs,
                    )
                    if e["stage"] == "closed":
                        prior = found
                        assert above and above["tick"] < row["tick"]
                        # Force the same image test on a high, empty reference.
                        # Aperture alone must not give away this negative.
                        _, test = measure(folder, above, binding, prior, empty=True)
                        yield dict(
                            group=tag,
                            layout=r["layout"],
                            phase="empty",
                            previous="",
                            **test,
                        )


def contrast(root, earlier):
    cells = {
        (name, segment): rows
        for group in DEV + TRANSFER
        for name, _, segment, rows, _ in old(group)
    }
    records = []
    for path in ("lift-interruptions.csv", "lift-development.csv"):
        with (REPORT / path).open(encoding="utf8") as src:
            records.extend(csv.DictReader(src))
    tag = "rapid-frames-27b"
    data, _ = load(tag)
    cells[tag, 4] = data["policy"][4]
    records.append(
        dict(
            batch=tag,
            segment=4,
            lift=43,
            side="right",
            before_lift="True",
            measured_mm="",
        )
    )
    for item in records:
        t = int(item["lift"])
        group, i = item["batch"], int(item["segment"])
        rows = cells[group, i]
        f = (root / "restart" if group == tag else earlier) / group / f"{i:03d}"
        binding = [
            e for r in rows[: t + 1] for e in r["events"] if e["event"] == "bind"
        ][-1]
        assert binding["side"] == item["side"]
        _, obs = measure(f, rows[t], binding)
        yield dict(
            group=group,
            segment=i,
            **obs,
            prior_alert=item["before_lift"],
            placed_mm=item["measured_mm"],
        )


def check(name, rows, write):
    text = encode(rows).encode()
    path = REPORT / name
    if write and not path.exists():
        with path.open("xb") as target:
            target.write(text)
    assert path.read_bytes() == text
    print(
        name,
        len(rows),
        dict(
            Counter((r.get("phase", r.get("prior_alert")), r["status"]) for r in rows)
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", type=Path, required=True)
    parser.add_argument("--earlier", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Assertions are required")
    cv2.setNumThreads(1)
    check("grip-pairs.csv", list(samples(args.local)), args.write)
    if args.earlier:
        check("grip-contrast.csv", list(contrast(args.local, args.earlier)), args.write)


if __name__ == "__main__":
    main()
