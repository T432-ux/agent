"""Record the original -ngl 99 setup with neither a CPU override nor managed memory."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess


def setting():
    return dict(
        gpu_layers=99,
        override=False,
        unified_memory="0",
        verifier=sha256(Path(__file__).read_bytes()).hexdigest(),
    )


def device():
    row = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=memory.total,memory.used,memory.free",
            "--format=csv,noheader,nounits",
        ],
        text=True,
    ).strip()
    total, used, free = map(int, row.split(","))
    return dict(total=total, used=used, free=free)


def check(path):
    pid = int(path.with_name("llama.pid").read_text())
    proc = Path("/proc") / str(pid)
    args = proc.joinpath("cmdline").read_bytes().decode().split("\0")[1:]
    assert args == [*json.loads(path.read_bytes())["server_args"], ""]
    assert args[args.index("-ngl") + 1] == "99"
    props = {}
    for raw in proc.joinpath("environ").read_bytes().split(b"\0"):
        k, _, v = raw.partition(b"=")
        if k in (b"GGML_CUDA_ENABLE_UNIFIED_MEMORY", b"LLAMA_ARG_OVERRIDE_TENSOR"):
            props[k] = v
    assert props == {b"GGML_CUDA_ENABLE_UNIFIED_MEMORY": b"0"}
    rows = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-compute-apps=pid,used_memory",
            "--format=csv,noheader,nounits",
        ],
        text=True,
    ).splitlines()
    (resident,) = [
        int(row.split(",")[1]) for row in rows if int(row.split(",")[0]) == pid
    ]
    assert resident > 16000, "Unexpectedly small GPU residency"
    return dict(setting=setting(), service_mib=resident, memory_mib=device())


if __name__ == "__main__":
    import sys

    if not __debug__:
        raise SystemExit("Assertions required")
    output = check(Path(sys.argv[1]))
    with Path(sys.argv[2]).open("x") as f:
        print(json.dumps(output), file=f)
    print(output)
