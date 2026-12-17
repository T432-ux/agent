"""Independent assignment of final-request proposals to actual simulated bodies."""

import math

COUNTS = (
    "appearance_vetoes",
    "controller_stop",
    "revised_requests",
    "premature",
    "incorrect_proposals",
    "incorrect_dispatches",
    "source_errors",
    "receiver_errors",
    "corrected",
    "correct_vetoes",
)


def identifies(region, kind, places, goal):
    if not region or region["kind"] != kind or goal is None:
        return False
    xy = [x / 1000 for x in region["xy_mm"]]
    close = [i for i, point in enumerate(places) if math.dist(point[:2], xy) < 0.045]
    return close == [goal]


def inspect(c, r, v, row):
    ev = r["events"]
    active = v["config"]["check_roles"]
    vetoes = [e for e in ev if e["kind"] == "appearance_veto"]
    seen = set()
    issued = {e["request"] for e in ev if e["kind"] in ("dispatch", "resume")}
    for e in vetoes:
        i = e["request"]
        q = r["requests"][i]
        assert active and i not in seen and i not in issued
        assert e["epoch"] == q["epoch"] and q["pair"] == e["pair"]
        assert e["at"] >= q["ready"]
        seen.add(i)
    assert len(vetoes) <= 2 and (r["status"] == "vetoed") == (len(vetoes) == 2)
    new = (
        r["change"]["tick"]
        if r["change"]
        else (v["start"] if c["family"] in ("static", "absent") else len(r["ticks"]))
    )
    trays = [t["xy"] for t in c["layout"]["trays"]]
    tally = dict.fromkeys(COUNTS, 0)
    tally.update(
        appearance_vetoes=len(vetoes), controller_stop=int(r["status"] == "vetoed")
    )
    details = []
    for e in ev:
        if e["kind"] != "submit" or e["tick"] < new:
            continue
        i = e["number"]
        q = r["requests"][i]
        pair = q["pair"]
        tally["revised_requests"] += 1
        if not pair or pair == "XX":
            tally["premature"] += int(c["pick"] is not None)
            continue
        bodies = r["ticks"][e["query_tick"]]["poses"]
        regs = e["regions"]
        source = q["holding"] or identifies(
            regs.get(pair[0]), "piece", bodies, c["pick"]
        )
        dest = identifies(regs.get(pair[1]), "tray", trays, c["tray"])
        bad = not (source and dest)
        tally["source_errors"] += int(not source and c["pick"] is not None)
        tally["receiver_errors"] += int(not dest and c["tray"] is not None)
        tally["incorrect_proposals"] += int(bad)
        tally["incorrect_dispatches"] += int(bad and i in issued)
        tally["correct_vetoes"] += int(bad and i in seen)
        details.append(
            dict(
                request=i,
                selected=pair,
                acceptable=not bad,
                sent=i in issued,
                veto=i in seen,
            )
        )
    if c["pick"] is None and issued:
        row["passed"] = False
    tally["corrected"] = int(row["passed"] and tally["correct_vetoes"] > 0)
    return dict(**row, **tally, choices=details, edit=c["name"].rsplit("-", 1)[1])
