"""Reconstruct three local, previously cached MDLs for the camera stand.

Only copies assets with known content hashes. Does not rewrite the benchmark
USD layer, change the model input, access a server, or publish any materials.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

BASE = (
    "https://omniverse-content-production.s3.us-west-2.amazonaws.com/Materials/2023_1/"
)
ASSETS = {
    "Base/Metals/Aluminum_Anodized.mdl": "5469bfef01fbd8c4b1784ed90884a29d93eb68ce6f27a8ae61803411ea3fb713",
    "Base/Metals/Aluminum_Anodized/Aluminum_Anodized_BaseColor.png": "d1d042502d7d94bca13cee10c63ab5b3801fb0a46e26d79169e13f5b9c7b5a31",
    "Base/Metals/Aluminum_Anodized/Aluminum_Anodized_ORM.png": "768f2dbb4f702a9624b912b431efd1a6a8e0ff3e93744cf54f3866ef8f7986e9",
    "Base/Metals/Aluminum_Anodized/Aluminum_Anodized_Normal.png": "6dc1cb1b23a9abd766188a85ccbad1a2639d0a9a334f284e359c6c5d4438608e",
    "Base/Metals/Aluminum_Cast.mdl": "78c3edb2398c7a48618ebe011a9a9d09802e56e1af041ea7797b115f934bce53",
    "Base/Metals/Aluminum_Cast/Aluminum_Cast_BaseColor.png": "03ab7494d37e1f6551a26894628c5fe03a65b4d85a09ed11337e184852a580b3",
    "Base/Metals/Aluminum_Cast/Aluminum_Cast_ORM.png": "571eba5a99da444b681609a722a29914490c6dae45d230dac471a45875211a4c",
    "Base/Metals/Aluminum_Cast/Aluminum_Cast_N.png": "812c0161ea14abc581cb35c47b33dc6005c089f8e82dca6cb4dd4832deb0556c",
    "Base/Plastics/Plastic_ABS.mdl": "996caa235e62010e15fcf8c820ffdf502a3c276fc416d3f95298e325adf44616",
}


def verify(folder):
    for name, expected in ASSETS.items():
        file = folder / name
        if not file.is_file() or sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError("Missing or changed material " + name)


def assemble(source, folder):
    """Identify only these nine items in the public HTTPS asset cache."""
    allowed = {h: k for k, h in ASSETS.items()}
    for p in source.iterdir():
        if (
            p.is_symlink()
            or p.suffix not in (".png", ".mdl")
            or not p.is_file()
            or p.stat().st_size > 7_000_000
        ):
            continue
        content = p.read_bytes()
        name = allowed.get(sha256(content).hexdigest())
        if name and not (folder / name).exists():
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as f:
                f.write(content)
    verify(folder)


def spec(folder):
    verify(folder)
    root = Path(__file__).resolve().parent
    files = [
        root / "materials.py",
        root / "launch.sh",
        *sorted((root / "exts").rglob("*.toml")),
        *sorted((root / "exts").rglob("*.py")),
    ]
    return dict(
        prefix=BASE,
        assets=ASSETS,
        code={
            str(p.relative_to(root)): sha256(p.read_bytes()).hexdigest() for p in files
        },
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--folder", type=Path, required=True)
    ap.add_argument("--copy-from", type=Path)
    a = ap.parse_args()
    if a.copy_from:
        assemble(a.copy_from, a.folder)
    print(json.dumps(spec(a.folder), sort_keys=True))
