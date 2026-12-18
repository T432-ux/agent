"""Score only the unmodified native result for each trial with a dispatch journal."""

from rua_dojo.protocol import PINS, REV, digest, files
from rua_resident.setting import setting
from rua_revision import checkpoint
from verify_rua_dojo import check_result
from verify_rua_pending import dispatch_matches
from .grade import REPORT, check_part


def measure(i, rows, journal, result):
    assert len(rows) + 1 == len(journal) and journal[-1] == {"end": True}
    check_part(rows)
    previous = 0
    for index, (r, m) in enumerate(zip(rows, journal[:-1], strict=True)):
        assert previous <= m["acquisition_start"] <= m["acquired"] <= m["sent"]
        assert m["valid"] is True and m["update"] is None and m["generation"] == 0
        assert m["seq"] == index and m["original"] == m["words"]
        dispatch_matches(r, m, previous)
        previous = m["completed"]
    events = [e for r in rows for e in r["events"]]
    checks = [e for e in events if e["event"] == "ridge"]
    terminal = rows[-1]["terminal"]
    claim = terminal == "finished" and any(
        e["event"] in ("finish_stack", "finish_hold") for e in events
    )
    return dict(
        layout=i,
        words=rows[0]["instruction"],
        key=["native", "original"],
        tool=next(
            (e["response"]["text"] for e in events if e["event"] == "select"), None
        ),
        commands=sum(m["committed"] is not None for m in journal[:-1]),
        terminal=terminal,
        claim=claim,
        retries=0,
        reason=next((e["reason"] for e in events if e["event"] == "reason"), None),
        ridge=checks,
        decisions=[
            [e["event"], e["response"]["text"]] for e in events if "response" in e
        ],
        violations=[],
        physical=result["success"],
        native=result["success"],
        passed=result["success"],
        score=result["score"],
    )


def grade_native(data, root):
    p = data["study"]["protocol"]
    n = len(p["layouts"])
    earlier = len(p["development_ids"])
    assert n == len(set(p["layouts"])) and p["development_ids"] == list(range(earlier))
    if p["adapter"] == "AgentPrecontact" and p["schema"] == "rua-restored-1":
        from rua_restored.protocol import GROUPS, sources
        from rua_restored.materials import template

        assert p["material_template"] == template()
        assert len(p["material_references"]) == n
        assert all(x["table"]["modules"] for x in p["material_references"])
        prefix = "restored"
    elif p["adapter"] == "AgentPrecontact":
        from rua_precontact.protocol import GROUPS, sources

        prefix = "precontact"
    elif p["adapter"] == "AgentMargins":
        from rua_margins.protocol import GROUPS, sources

        prefix = "margins"
    elif p["adapter"] == "AgentSense":
        from rua_sense.protocol import GROUPS, sources

        prefix = "sense"
    elif p["adapter"] == "AgentPeers":
        from rua_peers.protocol import GROUPS, sources

        prefix = "peers"
    else:
        assert p["adapter"] == "AgentForms"
        from rua_forms.protocol import GROUPS, sources

        prefix = "forms"
    assert p["schema"] == f"rua-{prefix}-1"
    assert GROUPS[(p["task"], p["seed"], n, earlier)] == p["suite"]
    assert data["label"] == f"{prefix}-{p['suite']}-27b"
    assert digest(p) in (REPORT / "PLAN.md").read_text()
    assert p["sources"] == files("AgentFeedback") | sources()
    assert p["gpu"] == setting() and "tensor_placement" not in p
    assert (
        data["memory"]["setting"] == p["gpu"] and data["memory"]["service_mib"] > 16000
    )
    assert data["samples"] and all(
        0 < used < total and 0 <= free <= total and 0 <= work <= 100
        for total, used, free, work in data["samples"]
    )
    assert p["repos"] == PINS and p["assets"] == REV
    assert p["profile"] == "27b" and p["endpoint"] == checkpoint.spec("27b")
    assert (
        p["engine"] == "compat-6.0.1"
        and p["control"] == "joint"
        and p["env"] == "arx_x5"
    )
    native = check_result(data["native"])
    if "interruption" in data:
        assert prefix == "margins"
        from .partial import verify

        verify(data, root)
    if "resumed" in data:
        import re

        assert prefix == "sense"
        saved = data["resumed"]
        before = check_result(saved["native"])
        cursor = saved["cursor"]
        assert cursor["details"] == saved["native"]["details"]
        assert (
            cursor["task_name"] == p["task"]
            and cursor["policy_name"] == p["adapter"]
            and cursor["eval_seed"] == p["seed"]
        )
        assert 0 < len(before) < n and native[: len(before)] == before
        assert cursor["completed_layout_ids"] == list(range(len(before)))
        assert not cursor["abandoned_layout_ids"] and not cursor["unstable_layout_ids"]
        assert len(saved["videos"]) == 3 * len(before)
        assert all(re.fullmatch(r"[0-9a-f]{64}", v) for v in saved["videos"].values())
        assert saved["memory"]["setting"] == p["gpu"]
        assert saved["samples"] and all(
            0 < used < total and 0 <= free <= total and 0 <= work <= 100
            for total, used, free, work in saved["samples"]
        )
    assert len(data["policy"]) == len(data["client"]) == len(native) <= n
    layouts = [r["layout_id"] for r in native]
    assert layouts == sorted(layouts) and set(layouts) <= set(range(n))
    reports = []
    for j, (rows, journal, result) in enumerate(
        zip(data["policy"], data["client"], native, strict=True)
    ):
        reports.append(measure(result["layout_id"], rows, journal, result))
        if root is not None:
            if prefix in ("precontact", "restored"):
                from rua_precontact.controller import Controller
            elif prefix == "margins":
                from rua_margins.controller import Controller
            elif prefix == "sense":
                from rua_sense.controller import Controller
            elif prefix == "peers":
                from rua_peers.controller import Controller
            else:
                from rua_forms.controller import Controller
            from rua_spancheck.planner import decide
            from .replay import replay

            replay(
                root / data["label"] / f"{j:03d}",
                rows,
                controller=Controller,
                planner=decide,
                forms=True,
                sense=prefix in ("sense", "margins", "precontact", "restored"),
                margins=prefix in ("margins", "precontact", "restored"),
            )
    return reports
