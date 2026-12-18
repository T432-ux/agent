"""Install exactly the transitive template pinned in the same benchmark release."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_dojo.fetch_assets import REV, REPO, PREFIX, inventory, obtain, valid  # noqa:E402

FILE = "Assets/Material/Templates/OmniUber_Automotive.mdl"
PIN = (104533, "68ca78b1737f0b296869b4f34a2087e6694804b0f6ec6236940e84d614c673c8")


def template():
    return dict(repo=REPO, release=REV, path=FILE, bytes=PIN[0], sha256=PIN[1])


def references(root, material):
    if not re.fullmatch(r"material_\d+", material):
        raise ValueError("Unsupported material path")
    folder = root / "Assets/Material" / material
    entries = sorted(folder.glob("*.mdl"))
    if not entries:
        raise ValueError("Missing material descriptor: " + material)
    return [
        md.name
        for md in entries
        if b"import ..::Templates::OmniUber_Automotive::" in md.read_bytes()
    ]


def check(root, name, digest):
    assert name.startswith(PREFIX) and ".." not in Path(name).parts
    actual = (root / name).read_bytes()
    if sha256(actual).hexdigest() != digest:
        raise ValueError("Mismatched scene file")
    data = json.loads(actual)
    return {
        k: dict(material=m, modules=references(root, m))
        for k, m in (
            ("table", data["Table"]["default"]),
            ("ground", data["Ground"]["materials"]["default"]),
        )
    }


def install(root, cache):
    src = cache / FILE
    if not valid(src, PIN):
        raise ValueError("Missing or incorrect original template in local cache")
    dst = root / FILE
    if not dst.exists():
        dst.parent.mkdir(exist_ok=True, parents=True)
        with dst.open("xb") as f:
            f.write(src.read_bytes())
    if not valid(dst, PIN):
        raise ValueError("Conflicting installed template")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--install", type=Path)
    args = parser.parse_args()
    if args.inventory:
        if not args.inventory.exists():
            parser.error("Provide existing pinned release metadata")
        listing = inventory(args.inventory)
        assert listing[FILE] == PIN
    if args.download:
        obtain(args.cache, FILE, PIN)
    if not valid(args.cache / FILE, PIN):
        parser.error(
            "No verified template in the cache. Supply --download for the original file."
        )
    if args.install:
        install(args.install, args.cache)
    print(json.dumps(template()))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions are required")
    main()
