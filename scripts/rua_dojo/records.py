"""Keep simulator-recorded RPC failures distinct from robot observations.

A directory without actions is accepted only for a failed call before the
first action, with one initial capture, matching local and native errors, and
a model transport log. There is no synthetic observation or empty action.
"""

from hashlib import sha256
import json
import re

TIMEOUT = "WsError: timed out"
CUDA_FAILURE = "CUDA error: an illegal memory access was encountered"


def slots(folder):
    folders = sorted(folder.glob("[0-9][0-9][0-9]"))
    if not all(d.is_dir() and d.name == f"{i:03d}" for i, d in enumerate(folders)):
        raise ValueError("Non-contiguous client episodes")
    return [d / "policy.jsonl" for d in folders]


def capture(path):
    if path.is_file():
        lines = path.read_bytes().splitlines()
        if not lines:
            raise ValueError("Empty policy trace")
        return [json.loads(line) for line in lines]
    d = path.parent.resolve(strict=True)
    # This is the original client directory, even through a joined view.
    run = d.parent
    image = d / "rgb-0000.npz"
    log = run / "policy.log"
    service = run.parent / f"service-{run.name}.log"
    if (
        list(d.iterdir()) != [image]
        or image.stat().st_size == 0
        or TIMEOUT not in log.read_text()
        or CUDA_FAILURE not in service.read_text()
    ):
        raise ValueError("No validated pre-action failure record")
    return {
        "error": TIMEOUT,
        "service": CUDA_FAILURE,
        "evidence": {
            k: sha256(f.read_bytes()).hexdigest()
            for k, f in (("frame", image), ("client", log), ("server", service))
        },
    }


def check_failure(item, native, index):
    if (
        set(item) != {"error", "service", "evidence"}
        or item["service"] != CUDA_FAILURE
        or item["error"] != TIMEOUT
        or native.get("error") != TIMEOUT
        or native["layout_id"] != index
        or native["success"] is not False
        or native["score"] != 0
        or set(item["evidence"]) != {"frame", "client", "server"}
        or not all(re.fullmatch("[0-9a-f]{64}", x) for x in item["evidence"].values())
    ):
        raise ValueError("Missing proof or mismatched service failure")
    return dict(
        phase="service_error",
        terminal="service_error",
        service_error=item,
        reason=item["error"],
        steps=None,
        events={},
        proposal=None,
        revision=None,
        model_calls=0,
        colour_order=None,
        inference_ms=None,
        first_policy_ms=None,
        control_interval_ms={},
    )
