"""Pin the optional 6.x fluid adapter. Neither task nor policy sources are replaced."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
import os

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_dojo.protocol import declaration, digest, read  # noqa: E402


def code():
    return {
        str(f.relative_to(HERE)): sha256(f.read_bytes()).hexdigest()
        for f in sorted(HERE.rglob("*"))
        if f.is_file() and f.suffix in (".py", ".toml", ".sh")
    }


def build(args):
    root = Path(os.environ["RUA_COMPAT_ROOT"]).resolve(strict=True)
    if (
        not args.compat6
        or args.sim_python != root / "pbd-bin/python"
        or args.sim_python.resolve() != HERE / "launch.sh"
    ):
        raise ValueError("Use the private PBD launcher")
    if (root / "pbd-bin/python3").resolve() != (root / "offline-bin/python3").resolve():
        raise ValueError("Unexpected secondary interpreter")
    base = argparse.Namespace(**vars(args))
    base.sim_python = root / "offline-bin/python"
    plan = declaration(base)
    sources = list(
        (root / "isaac/extscache").glob(
            "omni.physx-*/omni/physx/scripts/particleUtils.py"
        )
    )
    if len(sources) != 1:
        raise ValueError("Ambiguous particle utility")
    plan["software"]["simulator"]["pbd_compat"] = {
        "code": code(),
        "module": sha256(sources[0].read_bytes()).hexdigest(),
        "rule": "Omit drag and lift only if None. Reject all other values including numeric zero.",
    }
    return plan


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("bench", "assets", "policy-python", "sim-python", "out"):
        p.add_argument("--" + name, type=Path, required=True)
    for name in ("task", "model"):
        p.add_argument("--" + name, required=True)
    for name in ("count", "earlier", "seed"):
        p.add_argument("--" + name, type=int, required=True)
    p.add_argument("--compat6", action="store_true")
    p.add_argument("--verify", action="store_true")
    a = p.parse_args()
    plan = build(a)
    if a.verify:
        if read(a.out)["protocol"] != plan:
            raise ValueError("Changed study")
    else:
        with a.out.open("x") as f:
            json.dump(
                dict(when=datetime.now(timezone.utc).isoformat(), protocol=plan),
                f,
                indent=2,
            )
            f.write("\n")
    print(a.task, a.count, digest(plan))


if __name__ == "__main__":
    main()
