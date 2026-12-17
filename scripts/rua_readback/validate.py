"""Rebuild the independent question and its deterministic comparison."""

from hashlib import sha256
import json

from rua_transfer.serve_models import endpoint
from .occupants import compare, request


def check(board, goal, words, model, reply):
    body = request(board, words, endpoint(model)[0])
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    assert sha256(raw).hexdigest() == reply["request_sha256"]
    assert "image_sha256" not in reply and isinstance(reply["readback"], str)
    reason = compare(board, goal, reply["readback"])
    assert reply["rejected"] == reason
    assert reply["text"] == ("N" if reason else "Y")
    return reason
