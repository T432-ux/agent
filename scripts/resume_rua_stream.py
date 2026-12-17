"""Continue only a missing suffix of an interrupted, registered simulation batch."""

import argparse
from datetime import datetime, timezone
import importlib.metadata as packages
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts/rua_stream"), str(ROOT / "scripts/rua_transfer")]

from trial import Controller, play, sources, suite, verify, write  # noqa: E402
from verify_rua_stream import digest, fingerprint, outcome, read  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--server", type=Path, required=True)
    args = ap.parse_args()
    path = args.out
    m = read(path / "manifest.json")
    v = m["version"]
    lock = read(ROOT / "docs/agent-rua/stream/protocol.json")["registered"][path.name]
    assert digest(v) == lock["version"] and digest(m["cases"]) == lock["cases"]
    assert read(path.parent / lock["development"] / "manifest.json")["version"] == v
    assert v["sources"] == sources() and v["server"] == verify(
        lock["config"]["profile"], args.server
    )
    assert all(packages.version(k) == ver for k, ver in v["packages"].items())
    cases = [
        c
        for c in suite(m["split"])
        if not lock["families"] or c.family in lock["families"]
    ]
    assert digest([c.describe() for c in cases]) == lock["cases"]
    saved = []
    missing = []
    for i, case in enumerate(m["cases"]):
        record = path / f"{i:03}" / "record.json"
        if record.exists():
            if missing:
                raise ValueError("Only a missing suffix can be resumed")
            outcome(case, read(record), v)
            saved.append(fingerprint(record))
        else:
            if record.parent.exists() and any(record.parent.iterdir()):
                raise ValueError("Do not overwrite incomplete evidence")
            missing.append(i)
    if not missing or not saved:
        raise ValueError("No partial batch")
    write(
        path / f"resume-{len(saved)}.json",
        dict(
            when=datetime.now(timezone.utc).isoformat(), previous=saved, missing=missing
        ),
    )
    for i in missing:
        assert sources() == v["sources"]
        folder = path / f"{i:03}"
        folder.mkdir(exist_ok=True)
        c = cases[i]
        r = play(c, Controller(c.instruction, **v["config"]), folder)
        print(i, c.name, r["status"], len(r["ticks"]), flush=True)
    assert sources() == v["sources"]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    main()
