"""Small, non-executable, grounded action language over a loopback vision server.

The model sees only frame-local keys on camera images, user text, an optional pair
of calibrated views, optional measured motion and the last public execution result.
"""

import base64
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPConnection
import json
import re
import time

from serve_models import PROFILES

SYSTEM = (
    "Control a tabletop gripper. Black letter tags are directly ABOVE the colored patches they name. "
    "Small solids can be picked up. The two large rectangular colored areas are trays. "
    "Act on the latest user instruction, keeping unchanged requirements. "
    "For a transfer choose two uppercase letters in the CURRENT image: first the piece, "
    "then the destination tray. The tool will pick, carry, release and retreat. "
    "If the user cancels, the named piece is absent, or the evidence is insufficient, return XX. "
    "No prose. Never guess which piece moved from a single still."
)
HOLD_SYSTEM = (
    "You are controlling a gripper that is already carrying the piece. "
    "Choose the destination only. The large rectangular colored areas are trays. "
    "Each black letter tag is directly ABOVE the patch it names. "
    "Follow the latest instruction. Choose the requested tray in the CURRENT view. "
    "Choose X to hold still if cancelled, uncertain, or the requested tray is not visible."
)
MEMORIES = ("last", "pair", "delta")
FORMATS = ("brief", "json")
BRIEF = 'root ::= [A-H] [A-H] | "XX"\n'


@dataclass(frozen=True)
class Input:
    epoch: int
    instruction: tuple[str, ...]
    previous: object
    current: object
    feedback: str = ""
    holding: bool = False


def encode(shot):
    data = shot.labelled()
    url = "data:image/png;base64," + base64.b64encode(data).decode("ascii")
    return {"type": "image_url", "image_url": {"url": url}}, sha256(data).hexdigest()


def request(query, profile, memory, syntax):
    if memory not in MEMORIES or syntax not in FORMATS:
        raise ValueError("Unknown observation or action format")
    content = []
    images = []
    notes = []

    def say(s):
        content.append({"type": "text", "text": s})
        notes.append(s)

    def add(shot):
        image, digest = encode(shot)
        images.append({"tick": shot.tick, "rgbd": shot.fingerprint, "png": digest})
        content.append(image)

    if memory != "last" and query.previous is not None:
        ago = round((query.current.captured - query.previous.captured) / 1e6)
        if ago <= 0:
            raise ValueError("Exposure order is ambiguous")
        say(f"Earlier view, {ago} ms before current:")
        add(query.previous)
    say("Current view:")
    add(query.current)
    if memory == "delta" and query.previous is not None:
        shifts = query.current.changes(query.previous)
        say(
            "Measured piece displacements since earlier view, by current letter [right,up] in mm: "
            + json.dumps(shifts, separators=(",", ":"))
        )
    for i, text in enumerate(query.instruction):
        say(("User: " if not i else "User update: ") + text)
    if query.feedback:
        say("Execution feedback: " + query.feedback)
    name, _ = PROFILES[profile]
    params = {
        "model": name,
        "temperature": 0,
        "seed": 42,
        "max_tokens": 40,
        "stream": True,
        "stream_options": {"include_usage": True},
        "messages": [
            {"role": "system", "content": HOLD_SYSTEM if query.holding else SYSTEM},
            {"role": "user", "content": content},
        ],
    }
    if syntax == "brief":
        say(
            "Return one tray letter or X."
            if query.holding
            else "Return the two letters only."
        )
        params["grammar"] = "root ::= [A-HX]\n" if query.holding else BRIEF
    else:
        say(
            'Encode the destination as {"tray":"…"} or use X to stop.'
            if query.holding
            else 'Encode the two letters as {"pick":"…","tray":"…"}. Use X for both to abstain.'
        )
        slot = {"type": "string", "enum": list("ABCDEFGHX")}
        schema = {
            "type": "object",
            "properties": {"tray": slot}
            if query.holding
            else {"pick": slot, "tray": slot},
            "required": ["tray"] if query.holding else ["pick", "tray"],
            "additionalProperties": False,
        }
        params["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "transfer", "strict": True, "schema": schema},
        }
    return params, images, notes


def parse(result, syntax, holding=False):
    if syntax not in FORMATS:
        raise ValueError("Unknown action format")
    if syntax == "json":
        obj = json.loads(result)
        keys = {"tray"} if holding else {"pick", "tray"}
        if (
            not isinstance(obj, dict)
            or set(obj) != keys
            or not all(
                isinstance(v, str) and re.fullmatch("[A-HX]", v) for v in obj.values()
            )
        ):
            raise ValueError("Malformed transfer")
        result = obj.get("pick", "") + obj["tray"]
    if holding:
        if not isinstance(result, str) or not re.fullmatch("[A-HX]", result):
            raise ValueError("Malformed tray selection")
        # Internal notation only. H is a measured hold, never an image key here.
        return "XX" if result == "X" else "H" + result
    if not isinstance(result, str) or not re.fullmatch("[A-H]{2}|XX", result):
        raise ValueError("Malformed response")
    return result


def complete(params, profile, *, timeout=18):
    """Consume an actual SSE response. Never dispatch a partial prefix."""
    alias, port = PROFILES[profile]
    if params["model"] != alias:
        raise ValueError("Mismatched provider")
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    words, first, usage, finish, ended = [], None, {}, None, False
    body = json.dumps(params, ensure_ascii=False, separators=(",", ":")).encode()
    sent = time.monotonic_ns()
    try:
        connection.request(
            "POST", "/v1/chat/completions", body, {"Content-Type": "application/json"}
        )
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(
                f"Local inference failed ({response.status}): {response.read(240)!r}"
            )
        for line in response:
            if not line.startswith(b"data:"):
                continue
            record = line[5:].strip()
            if record == b"[DONE]":
                ended = True
                break
            event = json.loads(record)
            if event.get("error"):
                raise RuntimeError("Local inference error")
            if event.get("usage"):
                usage = event["usage"]
            for option in event.get("choices", []):
                piece = option.get("delta", {}).get("content")
                if piece:
                    first = first or time.monotonic_ns()
                    words.append(piece)
                finish = option.get("finish_reason") or finish
        end = time.monotonic_ns()
    finally:
        connection.close()
    if not (first and ended and finish == "stop" and usage.get("completion_tokens")):
        raise ValueError(f"Incomplete generation, reason {finish}")
    return dict(
        text="".join(words),
        sent=sent,
        first=first,
        end=end,
        input_tokens=usage["prompt_tokens"],
        output_tokens=usage["completion_tokens"],
        request_sha256=sha256(body).hexdigest(),
    )


def decide(query, profile, memory="delta", syntax="brief"):
    started = time.monotonic_ns()
    params, images, notes = request(query, profile, memory, syntax)
    answer = complete(params, profile)
    try:
        pair = parse(answer["text"], syntax, query.holding)
    except (ValueError, TypeError):
        # Preserve the actual response and its cost, including a partial abstention.
        pair = None
    return dict(
        **answer,
        epoch=query.epoch,
        started=started,
        ready=time.monotonic_ns(),
        captured=query.current.captured,
        holding=query.holding,
        images=images,
        notes=notes,
        pair=pair,
    )
