"""Check first refusals, observational recovery and unchanged simulator outcomes."""

import math
from rua_dojo.protocol import ROOT
from rua_intervention_report import run_report
from rua_vantage.protocol import sources
from verify_rua_dojo import check_episode
from verify_rua_glide import capture
from verify_rua_panel import check_joint, grade_menu
from verify_rua_stream import ms

REPORT = ROOT / "docs/agent-rua/dojo/vantage"


def verify_changes(events, rows):
    changes = []
    pending = None
    active = None
    for e in events:
        k = e["event"]
        t = e["tick"]
        if k == "tilt_refusal":
            assert pending is None and rows[t]["saved"]
            assert e["reason"] == "No sufficiently level placement"
            pending = "transit"
            active = e
        elif k == "transit":
            assert pending == "transit" and active["tick"] == t
            assert e["old_pick"] > 0.32 and e["old_place"] <= 0.32
            assert all(0 <= e[key] <= 0.32 for key in ("pick", "place"))
            assert any(
                math.isclose(e["old_top"] - e["top"], drop)
                for drop in (0.004, 0.008, 0.012, 0.016)
            )
            changes.append(e)
            pending = "bind"
        elif k == "bind" and pending == "bind":
            change = changes[-1]
            assert e["tick"] == t == change["tick"]
            assert change["side"] == e["side"]
            assert e["source"] == active["source"]
            assert e["place"]["floor"] == active["floor"]
            assert e["place"]["xy"] == active["support"]["xy"]
            assert change["top"] == e["top"]
            assert all(change[w] == e[w]["tilt"] for w in ("pick", "place"))
            assert e["top"] >= e["place"]["floor"] + e["pick"]["offset"] + 0.030
            pending = None
        elif k == "visibility_refusal":
            assert pending is None and rows[t]["saved"]
            assert e["reason"] in {
                "Landing surface occluded",
                "No unique current match",
                "Second view does not establish the landing surface",
            }
            pending = "reveal_patch"
            active = e
        elif k == "reveal_patch":
            assert pending == "reveal_patch" and active["tick"] == t
            assert e["margin"] >= max(0.008, e["initial"] + 0.004)
            assert 0.0 < e["travel"] < 0.22
            assert len(e["goal"]) == 6 and rows[t]["phase"] == "expose"
            changes.append(e)
            pending = "keep_grip"
        elif k == "keep_grip":
            assert pending == "keep_grip" and t > active["tick"] and rows[t]["saved"]
            assert e["margin"] >= 0.004
            a = e["evidence"]
            assert math.isclose(a["held"]["share"] - a["rest"]["share"], a["margin"])
            valid = (
                a["margin"] >= 0.25
                and a["held"]["share"] >= 0.5
                and e["lift"]["elevated"]
                and e["lift"]["seen"]
            )
            pending = "patch_observation" if valid else "blocked"
            measured_at = t
        elif k == "patch_observation":
            assert pending == "patch_observation" and t == measured_at
            prior, fresh = active["support"], e["measurement"]
            valid = (
                abs(fresh["width"] - prior["width"]) <= 0.006
                and abs(fresh["height"] - prior["height"]) <= 0.007
                and fresh["residual"] <= 1.1
                and math.dist(fresh["xy"], prior["xy"]) <= 0.007
            )
            pending = "recheck" if valid else "blocked"
            measured = fresh
        elif k == "recheck" and pending is not None:
            assert (
                pending == "recheck"
                and measured_at == t
                and e["measurement"] == measured
            )
            pending = None
        elif pending is not None and k not in ("arrive", "reason"):
            raise AssertionError("Unexpected command before recovery verification")
    if pending is not None:
        last = rows[-1]
        assert last["terminal"] == "stopped" or (
            pending == "keep_grip"
            and last["terminal"] is None
            and last["phase"] == "expose"
        )
        if pending == "blocked":
            assert last["tick"] == measured_at and last["action"] is None
    return changes


def check_trace(rows):
    info = check_episode(rows)
    initial = rows[0]
    assert len(info["instructions"]) == 1
    events = [e for r in rows for e in r["events"]]
    assert events[0]["event"] == "initial"
    changes = verify_changes(events, rows)
    replies = [e["response"] for e in events if e["event"] in ("decision", "review")]
    proposals = [e["operation"] for e in events if e["event"] == "program"]
    assert len(proposals) <= 1 and (not info["steps"] or proposals)
    moving = next(
        (
            r
            for r in rows
            if r["action"] is not None
            and any(
                abs(v - w) > 1e-6
                for k, items in r["action"].items()
                for v, w in zip(items, r["state"][k], strict=True)
            )
        ),
        None,
    )
    return dict(
        instruction=initial["instruction"],
        selection=proposals[0] if proposals else "X",
        input_sha=replies[0]["image_sha256"] if replies else None,
        steps=info["steps"],
        claim=info["terminal"] == "finished",
        status=info["terminal"],
        reason=info["reason"],
        calls=len(replies),
        input_tokens=sum(c["input_tokens"] for c in replies),
        output_tokens=sum(c["output_tokens"] for c in replies),
        first_reply_ms=ms(replies[0]["end"] - replies[0]["sent"]) if replies else None,
        decision_ms=ms(initial["decided"] - initial["started"]),
        first_changed_command_ms=ms(moving["done"] - initial["started"])
        if moving
        else None,
        elapsed_ms=info["elapsed_ms"],
        detail=dict(
            changes=changes,
            order=info["colour_order"],
            proposal=info["proposal"],
            revision=info["revision"],
            events=info["events"],
        ),
    )


def grade(data, root):
    result = grade_menu(
        data, root, "AgentVantage", "rua-vantage-1", sources, check_trace, "vantage"
    )
    changed = [r for r in result["rows"] if r["detail"]["changes"]]
    result["all"].update(
        changed=len(changed), changed_passes=sum(r["native"] for r in changed)
    )
    return result


if __name__ == "__main__":
    run_report(
        __doc__,
        REPORT,
        "episodes.jsonl.xz",
        "study.json",
        capture,
        grade,
        check_joint,
        ("n", "native", "changed", "changed_passes", "false_finish", "status"),
    )
