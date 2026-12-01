#!/usr/bin/env python3
"""Copy a bounded set of G1 files from an existing installation; never import SDK."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = {"a2d_sdk": "1.5.0", "cosine_bus": "2.0.0", "genie_msgs_pb": "0.8.0", "ruckig": "0.15.3"}


def normalized(name):
    return name.lower().replace("-", "_").replace(".", "_")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-packages", required=True, type=Path)
    parser.add_argument("--source-root", required=True, type=Path)
    args = parser.parse_args()
    site = args.site_packages.resolve()
    source = args.source_root.resolve()
    distributions = {normalized(d.metadata["Name"]): d for d in importlib.metadata.distributions(path=[str(site)])}
    copies = []
    skipped = []
    packages = {}
    for name, expected in PACKAGES.items():
        dist = distributions[name]
        if dist.version != expected:
            raise RuntimeError(f"{name}: expected {expected}, got {dist.version}")
        packages[name] = dist.version
        for entry in dist.files or []:
            relative = Path(str(entry))
            if relative.is_absolute() or ".." in relative.parts or "__pycache__" in relative.parts or relative.suffix == ".pyc":
                skipped.append({"distribution": name, "path": str(relative)})
                continue
            original = site / relative
            if not original.is_file():
                raise RuntimeError(f"Missing installed dependency: {original}")
            copies.append((original, ROOT / "vendor/python" / relative, name))

    model_root = source / "real_robot_g1/utils/agibot/G1"
    for name in ("model.urdf", "model.srdf", "head_intrinsic.json", "head_intrinsic_ours.json", "head_extrinsic.json", "head_extrinsic_ours.json"):
        copies.append((model_root / name, ROOT / "assets/g1" / name, "robot_description_and_calibration"))
    # These two scripts only subscribe; the camera script imports its arm-reader sibling.
    for name in ("read_arm_state.py", "read_three_cameras.py"):
        copies.append((source / "ag" / name, ROOT / "vendor/read_only" / name, "read_only_reference"))
    for original, destination in (
        ("智元精灵G01 GDK v1.5.0版使用指南-0710.pdf", "g1_gdk_v1.5.0.pdf"),
        ("智元精灵G1 产品手册.pdf", "g1_product_manual.pdf"),
        ("ag/G1_NATIVE_SDK.md", "G1_NATIVE_SDK.md"),
    ):
        copies.append((source / original, ROOT / "docs/reference" / destination, "reference"))

    # Validate all paths and existing content before writing anything.
    for original, destination, _ in copies:
        if not original.is_file():
            raise RuntimeError(f"Missing source: {original}")
        if destination.exists() and hashlib.sha256(destination.read_bytes()).digest() != hashlib.sha256(original.read_bytes()).digest():
            raise RuntimeError(f"Refusing to overwrite changed local file: {destination}")
    records = []
    for original, destination, group in copies:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            shutil.copy2(original, destination, follow_symlinks=True)
        data = destination.read_bytes()
        records.append({"path": str(destination.relative_to(ROOT)), "source": str(original), "group": group, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    manifest = {"created_at": datetime.now(timezone.utc).isoformat(), "source_site_packages": str(site), "source_repository": str(source), "packages": packages, "kind": "installed_runtime_snapshot_not_upstream_wheels", "skipped_installer_scripts_and_caches": skipped, "files": records}
    (ROOT / "vendor/manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"copied_files": len(records), "total_bytes": sum(r["bytes"] for r in records), "packages": packages}, indent=2))


if __name__ == "__main__":
    main()
