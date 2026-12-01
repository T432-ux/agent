from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]


def doctor():
    from .api import load_settings

    manifest = json.loads((ROOT / "vendor/manifest.json").read_text())
    errors = []
    if sys.version_info[:2] != (3, 10):
        errors.append("The installed native SDK requires CPython 3.10")
    for entry in manifest["files"]:
        path = ROOT / entry["path"]
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            errors.append(f"Vendor file changed or missing: {entry['path']}")
    modules = {}
    for name in ("a2d_sdk", "cosine_bus", "genie_msgs_pb", "ruckig", "numpy", "scipy", "PIL", "cv2", "openai"):
        try:
            spec = importlib.util.find_spec(name)
            modules[name] = (spec.origin or list(spec.submodule_search_locations or [])) if spec else None
            if spec is None:
                errors.append(f"Missing module: {name}")
        except (ImportError, ValueError) as exc:
            errors.append(f"{name}: {exc}")
    # Importing SDK modules is distinct from constructing a RobotDds/Controller.
    # All import-time logs are confined to a temporary local directory.
    (ROOT / "runs").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="import_check_", dir=ROOT / "runs") as directory:
        code = "from a2d_sdk.robot import RobotDds, RobotController, CosineCamera; from genie_msgs_pb.msg.MotionControlStatus_pb2 import MotionControlStatus; from cosine_bus.agibotdds_py3 import agibotdds; print('sdk_import_ok_no_robot_instances')"
        environment = dict(os.environ, PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION="python", PYTHONDONTWRITEBYTECODE="1", DYLOG_log_dir=directory)
        try:
            result = subprocess.run([sys.executable, "-B", "-c", code], cwd=directory, env=environment, capture_output=True, text=True, timeout=15)
            sdk_import = {"returncode": result.returncode, "stdout": result.stdout.strip(), "stderr": result.stderr.strip()}
            if result.returncode:
                errors.append("SDK import failed")
        except subprocess.TimeoutExpired:
            sdk_import = {"error": "SDK import timed out"}
            errors.append("SDK import timed out")
    model = ET.parse(ROOT / "assets/g1/model.urdf")
    mesh_uris = sorted({node.attrib["filename"] for node in model.findall(".//mesh")})
    # The current vendor model uses package://robot_model; no substitution is made.
    missing_meshes = [uri for uri in mesh_uris if not uri.startswith("package://robot_model/") or not (ROOT / "assets/robot_model" / uri.removeprefix("package://robot_model/")).is_file()]
    installed = {importlib.metadata.distribution(name).metadata["Name"]: importlib.metadata.version(name) for name in manifest["packages"]}
    prohibited = [d.metadata["Name"] for d in importlib.metadata.distributions() if d.metadata["Name"].lower() in {"torch", "torchvision", "transformers", "jax", "jaxlib", "openpi", "lerobot"}]
    if prohibited:
        errors.append(f"Unexpected VLA/training dependencies: {prohibited}")
    try:
        api_configuration = load_settings().summary()
    except ValueError as exc:
        api_configuration = {"configured": False, "reason": str(exc)}
    report = {"ok": not errors, "python": sys.version, "executable": sys.executable, "base_prefix": sys.base_prefix, "vendor_files_checked": len(manifest["files"]), "vendor_packages": installed, "modules": modules, "sdk_import_without_connection": sdk_import, "api_configuration": api_configuration, "openai_env_key_configured": bool(os.environ.get("OPENAI_API_KEY")), "missing_visual_mesh_count": len(missing_meshes), "missing_visual_meshes": missing_meshes, "calibration_verified": False, "motion_execution_tested": False, "errors": errors}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def observe(kind, seconds):
    config = json.loads((ROOT / "config/robot.json").read_text())
    # Imported reference scripts have this robot address as a constant.
    if config["robot_ip"] != "10.42.0.101" or config["discovery_uri"] != "http://10.42.0.101:2379":
        raise ValueError("Update the reference readers before changing the robot endpoint")
    path = ROOT / "runs" / (kind + "_" + datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
    script = ROOT / "vendor/read_only" / ("read_arm_state.py" if kind == "state" else "read_three_cameras.py")
    command = [sys.executable, "-B", str(script), "--connect", "--interface", config["interface"], "--locator-ip", config["locator_ip"], "--sample-seconds", str(seconds), "--output-dir", str(path)]
    # Do not start a persistent server or issue any robot commands.
    process = subprocess.Popen(command, cwd=ROOT, env=os.environ.copy())
    try:
        result = process.wait(timeout=seconds + 25)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        print("Observation subprocess timed out", file=sys.stderr)
        result = 1
    print(f"Observation files: {path}")
    return result


def main():
    parser = argparse.ArgumentParser(description="GPT / AGIBOT G1 workspace tools")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="Verify local dependencies; does not connect to G1")
    api_check = commands.add_parser("api-check", help="Verify GPT API tool calling; does not connect to G1")
    api_check.add_argument("--source", choices=("codex", "env"), default="codex")
    for name, description in (("state", "Read live arm feedback"), ("cameras", "Save three camera snapshots locally")):
        sub = commands.add_parser(name, help=description)
        sub.add_argument("--seconds", type=int, choices=range(1, 16), default=5, metavar="1..15")
    from .agent_cli import add_commands
    add_commands(commands)
    from .g1_cli import add_commands as add_g1_commands
    add_g1_commands(commands)
    args = parser.parse_args()
    if args.command.startswith("g1-"):
        from .g1_cli import run
        return run(args, ROOT)
    if args.command.startswith("agent-"):
        from .agent_cli import run
        return run(args, ROOT)
    if args.command == "api-check":
        from .api import load_settings, probe_api
        from openai import APIError

        try:
            report = probe_api(load_settings(args.source))
        except ValueError as exc:
            report = {"ok": False, "error": str(exc)}
        except APIError as exc:
            # Provider error bodies may echo request content or headers.
            report = {"ok": False, "error_type": type(exc).__name__, "status_code": getattr(exc, "status_code", None)}
        path = ROOT / "runs" / ("api_check_" + datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6] + ".json")
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        print(f"API check report: {path}")
        return 0 if report["ok"] else 1
    return doctor() if args.command == "doctor" else observe(args.command, args.seconds)


if __name__ == "__main__":
    raise SystemExit(main())
