"""Read-only Stage 6 evidence. No import from the agent, and no controller access."""

from __future__ import annotations

import json
import lzma
from collections import deque
from functools import lru_cache
from threading import Lock

from prepare import CACHE, STAGE, rows

CAMERAS = ("head", "left_wrist", "right_wrist")
FIELDS = (
    "group",
    "task",
    "layout",
    "seed",
    "seen",
    "kind",
    "words",
    "tool",
    "requirement",
    "commands",
    "observations",
    "native",
    "native_score",
    "strict",
    "false_finish",
    "reason",
    "terminal",
    "violations",
    "retries",
    "verified_placements",
    "press_after",
    "layout_sha256",
    "protocol_sha256",
    "physical",
    "controller_completed",
)


def key(row):
    return f"{row['group']}.{int(row['layout'])}"


class Archive:
    def __init__(self):
        self.index = {
            key(r): {k: r[k] for k in FIELDS} for r in rows(STAGE / "episodes.csv")
        }
        self.media = {}
        self.trace_lock = Lock()
        for item in self.index.values():
            item["id"] = key(item)
            item["views"] = []
        for table in ("held", "interruptions"):
            for row in rows(STAGE / f"{table}.csv"):
                self.index[key(row)]["timing"] = row
        for row in rows(STAGE / "clarified.csv"):
            record = self.index["clarified-held-27b." + row["layout"]]
            if row["layout_sha256"] != record["layout_sha256"]:
                raise ValueError("Unmatched clarification log")
            # Recomputed from commit timestamps, including the two holds
            # that end before a full readback and are missing in held.csv.
            for field in ("first_hold_ms", "first_motion_ms", "decision_ms", "stale"):
                record["timing"][field] = row[field]
            record["timing"]["accepted_tick"] = row["trigger"]
            record["timing"]["source"] = "clarified.csv"
        for row in rows(STAGE / "examples.csv"):
            record = self.index[key(row)]
            cam = row["camera"].removeprefix("cam_")
            record["caption"] = row["description"]
            path = STAGE / "media" / row["file"]
            if path.is_file():
                self.media[key(row), cam] = path
        for row in rows(STAGE / "video-index.csv"):
            record = self.index[key(row)]
            cam = row["camera"].removeprefix("cam_")
            path = CACHE / "videos" / row["path"]
            if path.is_file() and path.stat().st_size == int(row["bytes"]):
                self.media[key(row), cam] = path
            if (key(row), cam) in self.media:
                record["views"].append(cam)
            if record.setdefault("frames", int(row["frames"])) != int(row["frames"]):
                raise ValueError(f"Different camera lengths in {key(row)}")

    def trace(self, ident):
        record = self.index[ident]
        # Decoding an entire group concurrently can briefly use hundreds of MB.
        with self.trace_lock:
            return group_traces(record["group"])[int(record["layout"])]


def joints(state):
    if not state:
        return None
    return [
        round(v, 5)
        for side in ("left", "right")
        for part in ("arm", "ee")
        for v in state.get(f"{side}_{part}_joint_state", [])
    ]


def compact_trace(policy, messages):
    changes, series = [], []
    previous = None
    origin = "acquired" if messages and "acquired" in messages[0] else "sent"
    start = messages[0][origin] if messages else 0

    def relative(stamp):
        return None if stamp is None else round((stamp - start) / 1e6, 3)

    for i, (proposal, line) in enumerate(zip(policy, messages, strict=True)):
        if i != line["seq"]:
            raise ValueError("Unaligned sensor log")
        current = proposal["phase"], line["generation"]
        if current != previous:
            changes.append(
                {
                    "step": i,
                    "phase": current[0],
                    "generation": current[1],
                    "words": line["words"],
                }
            )
            previous = current
        # Tick numbers restart on an instruction change. Video uses the
        # continuous acquisition sequence, not a cell's internal clock.
        series.append(
            {
                "actual": joints(proposal["state"]),
                "proposed": joints(proposal["action"]),
                "candidate": joints(line.get("candidate")),
                "sent": line["committed"] is not None,
                "valid": line["valid"],
                "observed_ms": relative(line.get("acquired")),
                "committed_ms": relative(line["committed"]),
                "applied_ms": relative(line.get("applied")),
                "has_apply_log": "applied" in line,
                "latency": round((proposal["decided"] - proposal["started"]) / 1e6, 2),
                "events": list(
                    dict.fromkeys(event["event"] for event in proposal["events"])
                ),
            }
        )
    return {"time_origin": origin, "changes": changes, "series": series}


@lru_cache(maxsize=3)
def group_traces(group):
    path = STAGE / group / "episodes.jsonl.xz"
    with lzma.open(path, "rt", encoding="utf8") as source:
        data = json.load(source)
    if data["label"] != group:
        raise ValueError("Group mismatch")
    remaining = deque(data["policy"])
    traces = []
    for client in data["client"]:
        messages = client[:-1]
        policy = []
        while len(policy) < len(messages):
            policy.extend(remaining.popleft())
        traces.append(compact_trace(policy, messages))
    if remaining:
        raise ValueError("Unmatched policy fragments")
    return traces
