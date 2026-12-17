"""Serve and verify the independently quantized policy on the same Qwen3.8 endpoint."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from rua_transfer.serve_models import (  # noqa: E402
    check_weights,
    endpoint,
    sha256,
    spec as original,
    verify as verify_original,
)

RELEASE = "Haodong082399/Fast-RUA-27B-RL"
REVISION = "5b1079a212feeb20c649c516d46acc64227d5a44"
FILES = ("Fast-RUA-27B-RL-Q4_K_M.gguf", "mmproj-Fast-RUA-27B-RL-f16.gguf")
INPUT = {
    "model-00001-of-00002.safetensors": "82a9f8e10fc5ea16a5896ea3bd2fd53334b2e06a8025868c69598b27d3915c60",
    "model-00002-of-00002.safetensors": "d3e9dbbd33ce68c4f83fe3e71aeeb7c386e1f1c35e8877bdd95f6859d736a559",
}
LOCK = ROOT / "docs/agent-rua/revision/weights.json"
PROFILES = ("4b", "27b", "fast")


def profile(release):
    if release not in PROFILES:
        raise ValueError("Unknown deployment")
    # Packet-level model field names the transport endpoint, held identical
    # for the two Qwen3.8 deployments. Hashes bind it to the actual process.
    return "27b" if release == "fast" else release


def spec(release):
    d = original(profile(release))
    if release != "fast":
        return d
    record = json.loads(LOCK.read_bytes())
    if (
        record["source"] != RELEASE
        or record["revision"] != REVISION
        or record["input"] != INPUT
    ):
        raise ValueError("Unknown checkpoint")
    hashes = record["weights"]
    if set(hashes) != set(FILES) or not all(
        re.fullmatch("[0-9a-f]{64}", h) for h in hashes.values()
    ):
        raise ValueError("Provide both output hashes")
    d.update(model=RELEASE, revision=REVISION, weights=hashes, conversion=sha256(LOCK))
    opts = d["server_args"]
    for flag, name in zip(("-m", "--mmproj"), FILES, strict=True):
        opts[opts.index(flag) + 1] = name
    return d


def verify(release, service):
    if release != "fast":
        return verify_original(release, service)
    expected = spec(release)
    recorded = json.loads(service.read_bytes())
    if any(recorded.get(k) != v for k, v in expected.items()):
        raise ValueError("Unexpected launch description")
    pid = int(service.with_name("llama.pid").read_text())
    proc = Path("/proc") / str(pid)
    command = (proc / "cmdline").read_bytes().decode().split("\0")
    if sha256(proc / "exe") != expected["server_binary"] or command[1:] != [
        *expected["server_args"],
        "",
    ]:
        raise ValueError("Different launcher, options or endpoint")
    check_weights(expected, proc / "cwd")
    name, url = endpoint(profile(release))
    local = build_opener(ProxyHandler({}))
    with local.open(url + "/models", timeout=5) as resp:
        if [m["id"] for m in json.load(resp)["data"]] != [name]:
            raise ValueError("Unverified server identity")
    return expected


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--weights", type=Path, default=ROOT / ".runtime/fast-rua")
    ap.add_argument(
        "--server", type=Path, default=ROOT / ".runtime/server/llama-server"
    )
    ap.add_argument(
        "--cuda-libs", type=Path, default=Path("/usr/local/cuda-12.8/lib64")
    )
    a = ap.parse_args()
    server, path, folder = a.server.resolve(), a.out.resolve(), a.weights.resolve()
    config = spec("fast")
    if sha256(server) != config["server_binary"]:
        raise ValueError("Use the same engine for both checkpoints")
    check_weights(config, folder)
    env = dict(
        os.environ,
        CUDA_VISIBLE_DEVICES="0",
        LD_LIBRARY_PATH=f"{server.parent}:{a.cuda_libs.resolve()}",
    )
    config["device"] = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=name,compute_cap,driver_version,memory.total",
            "--format=csv",
        ],
        text=True,
    ).strip()
    config["libraries"] = {
        p.name: sha256(p)
        for p in sorted(server.parent.glob("*.so*"))
        if p.is_file() and not p.is_symlink()
    }
    path.mkdir(parents=True)
    (path / "server.json").write_text(json.dumps(config, indent=2) + "\n")
    (path / "llama.pid").write_text(str(os.getpid()) + "\n")
    os.chdir(folder)
    os.execve(server, [str(server), *config["server_args"]], env)


if __name__ == "__main__":
    main()
