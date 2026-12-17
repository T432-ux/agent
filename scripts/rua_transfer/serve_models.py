"""Offline inference for the paired local study. The 4B handoff remains immutable."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from rua_stage3.serve import SERVER_KEYS, sha256, verify_live  # noqa: E402

PROFILES = {
    "4b": ("g1-qwen3vl-4b", 18746),
    "27b": ("rua-qwen38-27b", 18747),
}
LARGE = {
    "model": "bartowski/Qwen3.8-27B-GGUF",
    "revision": "87410e7b9a5c21e6ca70c0c9cc5237de909fe621",
    "weights": {
        "Qwen3.8-27B-Q4_K_M.gguf": "880a52af8317974f7b4b064a6bc29ff49e188b91aa218e08eea3078b6b1cc673",
        "mmproj-Qwen3.8-27B-f16.gguf": "cb0a71fe9b84af2552fc6260acf8e9773a29d115c683aba01c72a7ac537b212b",
    },
}


def endpoint(profile):
    name, port = PROFILES[profile]
    return name, f"http://127.0.0.1:{port}/v1"


def spec(profile):
    handoff = json.loads(
        (ROOT / "runs/g1_baseline_20261214/provenance.json").read_bytes()
    )
    meta = {k: handoff[k] for k in SERVER_KEYS}
    alias, port = PROFILES[profile]
    if profile == "27b":
        meta.update(LARGE)
        options = meta["server_args"]
        weights, vision = LARGE["weights"]
        for key, value in (
            ("-m", weights),
            ("--mmproj", vision),
            ("--alias", alias),
            ("--port", str(port)),
        ):
            options[options.index(key) + 1] = value
    return meta


def verify(profile, file):
    """Use explicit model identities at both ends of the simulator/planner link."""
    if profile == "4b":
        return verify_live(file)
    meta = spec(profile)
    saved = json.loads(file.read_bytes())
    if any(saved[k] != meta[k] for k in SERVER_KEYS):
        raise ValueError("Model metadata differs from the paired protocol")
    pid = int(file.with_name("llama.pid").read_text())
    proc = Path("/proc") / str(pid)
    name, url = endpoint(profile)
    args = (proc / "cmdline").read_bytes().decode().split("\0")
    if (
        args[1:] != [*meta["server_args"], ""]
        or sha256(proc / "exe") != meta["server_binary"]
    ):
        raise ValueError("Live inference executable or arguments differ")
    check_weights(meta, proc / "cwd")
    opener = build_opener(ProxyHandler({}))
    with opener.open(url.removesuffix("/v1") + "/health", timeout=5) as response:
        if json.load(response).get("status") != "ok":
            raise ValueError("Model is unavailable")
    with opener.open(url + "/models", timeout=5) as response:
        if [model["id"] for model in json.load(response)["data"]] != [name]:
            raise ValueError("Wrong local model loaded")
    return meta


def check_weights(meta, directory):
    for filename, expected in meta["weights"].items():
        if sha256(directory / filename) != expected:
            raise ValueError(f"Weight file differs: {filename}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=PROFILES, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--weights", type=Path)
    parser.add_argument(
        "--cuda-libs", type=Path, default=Path("/usr/local/cuda-12.8/lib64")
    )
    parser.add_argument(
        "--server", type=Path, default=ROOT / ".runtime/server/llama-server"
    )
    args = parser.parse_args()
    out = args.out.resolve()
    server = args.server.resolve()
    cuda = args.cuda_libs.resolve()
    if args.model == "4b":
        original = ROOT / "scripts/rua_stage3/serve.py"
        cli = [
            sys.executable,
            "-B",
            str(original),
            "--out",
            out,
            "--server",
            server,
            "--cuda-libs",
            cuda,
        ]
        if args.weights:
            cli.extend(["--weights", args.weights])
        os.execv(sys.executable, list(map(str, cli)))
    weights = (args.weights or ROOT / ".runtime/qwen38").resolve()
    meta = spec(args.model)
    if sha256(server) != meta["server_binary"]:
        raise ValueError("Use the same inference build as the control")
    check_weights(meta, weights)
    env = dict(
        os.environ, LD_LIBRARY_PATH=f"{server.parent}:{cuda}", CUDA_VISIBLE_DEVICES="0"
    )
    meta["device"] = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=name,compute_cap,driver_version,memory.total",
            "--format=csv",
        ],
        text=True,
    ).strip()
    meta["version_output"] = subprocess.check_output(
        [server, "--version"], env=env, stderr=subprocess.STDOUT, text=True
    )
    meta["libraries"] = {
        f.name: sha256(f)
        for f in sorted(server.parent.glob("*.so*"))
        if f.is_file() and not f.is_symlink()
    }
    out.mkdir(parents=True)
    (out / "server.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf8")
    (out / "llama.pid").write_text(str(os.getpid()) + "\n", encoding="ascii")
    os.chdir(weights)
    os.execve(server, [str(server), *meta["server_args"]], env)


if __name__ == "__main__":
    main()
