"""Independent checks for the physical slip and identical-endpoint controls. Standard library only."""

import math


def endpoints(m, records):
    pairs = {}
    for c, r in zip(m["cases"], records, strict=True):
        if c["family"] in ("return", "order"):
            pairs.setdefault(c["name"][:-1], []).append((c, r))
        if c["family"] == "still":
            assert not c["order"] and c["pick"] is None
    for group in pairs.values():
        (a, x), (b, y) = group
        assert a["layout"] == b["layout"] and a["instruction"] == b["instruction"]
        assert a["tray"] == b["tray"] and a["pick"] != b["pick"]
        for c in (a, b):
            assert len(c["order"]) == (1 if c["family"] == "return" else 2)
            assert c["pick"] == c["order"][-1]
        for t in (0, 6, 12):
            assert x["ticks"][t]["frame"] == y["ticks"][t]["frame"]
            assert x["ticks"][t]["poses"] == y["ticks"][t]["poses"]
        assert x["ticks"][3]["frame"] != y["ticks"][3]["frame"]
        if a["family"] == "order":
            assert a["order"] == list(reversed(b["order"]))
            assert x["ticks"][9]["frame"] != y["ticks"][9]["frame"]
        u, v = x["requests"][0], y["requests"][0]
        assert all(u["images"][k] == v["images"][k] for k in (0, -1))
        identical = u["request_sha256"] == v["request_sha256"]
        assert identical == (m["version"]["config"]["mode"] == "endpoints")
    return len(pairs)


def supplement(c, r, v, base, phases):
    """Allow one aborted transport only if a measured grasp loss caused it."""
    rows = r["ticks"]
    expected = {"slip": 1, "twice": 2}.get(c["family"], 0)
    where = []
    for i, row in enumerate(rows):
        if row["phase"] == "carry" and rows[i - 1]["phase"] != "carry":
            k = i + c["lag"]
            if k < len(rows) and rows[k]["phase"] == "carry" and len(where) < expected:
                where.append(k)
    assert r["fixture"] == [
        e for k in where for e in [[k, "slippery"], [k + 4, "restore"]]
    ]
    losses = [e for e in r["events"] if e["kind"] == "contact_lost"]
    retried = False
    lost_ms = []
    drift = []
    for i, e in enumerate(losses):
        tick = e["tick"]
        assert rows[tick]["actual"][6] < 0.014
        assert abs(e["jaw_mm"] - rows[tick]["actual"][6] * 1000) < 1e-6
        if i < len(where) and where[i] <= tick:
            lost_ms.append(round((e["at"] - rows[where[i]]["issued"]) / 1e6, 3))
            source = c["pick"]
            start = rows[where[i]]["poses"][source]
            drift.append(
                round(
                    math.dist(
                        start[:2],
                        rows[min(tick + 8, len(rows) - 1)]["poses"][source][:2],
                    )
                    * 1000,
                    2,
                )
            )
        later = [a for a in r["events"] if a["kind"] == "dispatch" and a["tick"] > tick]
        if later:
            assert v["config"]["recover"] and i == 0 and not retried
            proposal = r["requests"][later[0]["request"]]
            assert proposal["images"][-1]["tick"] > tick
            assert any(f["phase"] == "rescan" for f in rows[tick : later[0]["tick"]])
            assert e["epoch"] < later[0]["epoch"]
            retried = True
    if not v["config"]["recover"]:
        assert not retried
    if losses:
        assert losses[-1]["tick"] >= 12
    full = [
        "descend",
        "close",
        "lift",
        "carry",
        "lower",
        "release",
        "withdraw",
        "clear",
    ]
    selected = [p for p in phases if p in full]
    if retried:
        ordered = selected == full[:4] + full
        base["passed"] = bool(
            ordered
            and len(losses) == 1
            and base["transferred"]
            and r["status"] == "verified"
        )
    vetoes = [e for e in r["events"] if e["kind"] == "appearance_veto"]
    for e in vetoes:
        assert v["config"]["guard"] and e["pair"] == r["requests"][e["request"]]["pair"]
        assert not any(
            k.get("request") == e["request"] and k["kind"] == "dispatch"
            for k in r["events"]
        )
    base["appearance_vetoes"] = len(vetoes)
    base["controller_stop"] = r["status"] == "vetoed"
    base["first_abstention"] = r["requests"][0]["pair"] == "XX"
    if c["pick"] is not None and base["passed"]:
        final = [e["poses"][c["pick"]][:3] for e in rows[-6:]]
        base["passed"] = max(math.dist(f, final[-1]) for f in final) < 0.002
    if expected:
        base["passed"] &= len(where) == expected and len(losses) == expected
    base.update(
        bouts=len(where),
        losses=len(losses),
        retried=retried,
        detection_ms=lost_ms,
        slip_offset_mm=drift,
        second_stop=len(losses) == 2
        and r["status"] == "tracking_stopped"
        and base["close"] == 2,
    )
    return base
