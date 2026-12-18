"""Rebuild sim outcomes, counterfactuals and interruption timing without a model."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
from statistics import median

from rua_dojo.protocol import digest
from rua_six_audit.grade import REPORT, split
from verify_rua_stage6 import load


def labels():
    return sorted(folder.name for folder in REPORT.glob("*-27b") if folder.is_dir())


def ledger(name, rows, write):
    if not rows:
        raise ValueError("Empty table")
    stream = StringIO()
    writer = csv.DictWriter(
        stream,
        fieldnames=list(dict.fromkeys(k for row in rows for k in row)),
        lineterminator="\n",
    )
    writer.writeheader()
    writer.writerows(rows)
    payload = stream.getvalue().encode()
    target = REPORT / name
    if write:
        target.write_bytes(payload)
    assert target.read_bytes() == payload, name
    print(name, len(rows), sha256(payload).hexdigest())


def purpose(p, layout, key):
    if p["suite"] == "held":
        return "held_" + key[0]
    if p["suite"] == "interrupt":
        return "cancel" if key[0] == "cancel" else "replacement"
    if "intervention" not in p:
        return "native"
    if p["suite"] == "fresh" and layout == 0:
        return "calibration"
    if key[0] == "reject":
        return "reject"
    if p["suite"] == "known" and layout == 6:
        return "recovery"
    if p["suite"] == "known" and layout >= 7:
        return "two_moves"
    return "request"


def conditions(rows):
    """Keep new instructions distinct from new layouts and from safety checks."""
    batches = {}
    for row in rows:
        kind = row["kind"]
        cohort = ""
        if kind.startswith("held_"):
            if row["group"] == "clarified-held-27b":
                cohort = "repeat" if row["layout"] < 20 else "additional"
            elif row["group"] == "crossing-held-27b":
                cohort = "matched_words"
            else:
                cohort = "additional" if row["layout"] >= 7 else "initial"
            if kind in ("held_single", "held_exchange", "held_return"):
                kind = "landing"
        key = row["group"], row["task"], row["seen"], cohort, kind
        batches.setdefault(key, []).append(row)
    for (label, task, seen, cohort, kind), batch in batches.items():
        sizes = len(batch)
        counts = {
            k: sum(item.get(k, 0) for item in batch)
            for k in ("strict", "physical", "false_finish")
        }
        yield dict(
            group=label,
            task=task,
            seen=seen,
            corrections=cohort,
            kind=kind,
            layouts="|".join(str(item["layout"]) for item in batch),
            scheduled=sizes,
            observed=sum(r["kind"] != "environment" for r in batch),
            **counts,
            strict_percent=round(100 * counts["strict"] / sizes, 2),
        )


def pairs(rows):
    """A comparison requires the same initial layout, instruction and external goal."""
    lookup = {(r["group"], r["layout"]): r for r in rows}
    assert len(lookup) == len(rows)
    for older, newer, count in (
        ("guarded-known", "steady-pair", 2),
        ("steady-fresh", "sense-words", 11),
        ("forms-pickup-new", "sense-pickup", 4),
        ("sense-pickup", "margins-pickup", 6),
        ("forms-stack-dev", "peers-stack", 3),
        ("peers-stack", "sense-stack", 6),
        ("forms-stack-new", "sense-clutter", 3),
        ("peers-random", "sense-patterns", 3),
        ("sense-patterns", "margins-patterns", 5),
        ("margins-first", "precontact-clutter", 4),
        ("precontact-clutter", "restored-clutter", 7),
        ("midcourse-held", "revised-held", 7),
        ("revised-held", "transit-held", 7),
        ("crossing-held", "clarified-held", 20),
    ):
        if (newer + "-27b", 0) not in lookup:
            continue
        for i in range(count):
            before, after = [lookup[n + "-27b", i] for n in (older, newer)]
            columns = (
                "task",
                "seed",
                "layout",
                "layout_sha256",
                "kind",
                "words",
                "requirement",
            )
            assert all(before[k] == after[k] for k in columns)
            assert after["seen"] == 1
            yield dict(
                earlier=before["group"],
                later=after["group"],
                **{k: before[k] for k in columns},
                physical_before=before["physical"],
                physical_after=after["physical"],
                strict_before=before["strict"],
                strict_after=after["strict"],
                change=after["strict"] - before["strict"],
                earlier_stop=before["reason"],
                later_stop=after["reason"],
            )


def episodes(data, results):
    label = data["label"]
    p = data["study"]["protocol"]
    observations = iter(split(data))
    by_id = {r["layout"]: r for r in results}
    assert len(by_id) == len(results)
    for i, key in enumerate(p["layouts"]):
        common = dict(
            group=label,
            task=p["task"],
            seed=p["seed"],
            layout=i,
            seen=int(i in p["development_ids"]),
            layout_sha256=key,
            protocol_sha256=digest(p),
        )
        if i not in by_id:
            yield (
                dict(**common, kind="environment", reason="No controller observation"),
                None,
            )
            continue
        r = by_id[i]
        _, _, parts, messages = next(observations)
        events = [e for x in parts[-1] for e in x["events"]]
        tags = Counter(e["event"] for e in events)
        kind = purpose(p, i, r["key"])
        times = r.get("timing")
        observed = tags["placement"]
        data_row = dict(
            **common,
            kind=kind,
            words=r["words"],
            tool=next(
                (e["response"]["text"] for e in events if e["event"] == "select"), None
            ),
            requirement="/".join(r["key"]),
            commands=r["commands"],
            observations=len(messages) - 1,
            segments=len(parts),
            physical=int(r["physical"]),
            controller_completed=int(r["claim"]),
            false_finish=int(r["claim"] and not r["physical"]),
            strict=int(r["passed"]),
            native=int(r["native"]),
            native_score=r["score"],
            terminal=r["terminal"] or "simulator",
            reason=r["reason"],
            violations="|".join(map(str, r["violations"])),
            resets=r.get("resets"),
            retries=r["retries"],
            verified_placements=observed,
            measured_moves=len(r["moves"]) if "moves" in r else None,
            press_after="|".join(str(w["after"]) for w in r.get("presses", [])),
            releases=len(r["releases"]) if "releases" in r else None,
            protected_drift_mm=r.get("fixed_mm"),
            surface_checks=tags["ridge"],
            extra_edges=tags["alternate_edge"],
            texture_checks=tags["material"],
            arc_checks=tags["support_arcs"],
            orthogonal_pick=tags["other_faces"],
            appearance_checks=tags["appearance"],
            precontact_checks=tags["precontact"],
            precontact_denied=sum(
                e["event"] == "precontact" and not e["confirmed"] for e in events
            ),
            revised_candidates=tags["reconsider_shapes"],
            second_view=tags["second_view"],
            visible_again=tags["visible_again"],
            candidates_from_model=tags["ground"] + tags["single"],
            action_window_ms=round(
                (messages[-2]["completed"] - messages[0]["sent"]) / 1e6, 3
            ),
        )
        if not times:
            yield data_row, None
            continue
        proofs = times.get("proof", [])
        spans = [x for x in proofs if x["span_ns"]]
        frames = sum(v["frames"] - 1 for v in spans)
        duration = sum(v["span_ns"] for v in spans)
        motion = times.get("first_new_transfer_ms")
        yield (
            data_row,
            dict(
                group=label,
                layout=i,
                kind=kind,
                words=r["words"],
                strict=int(r["passed"]),
                physical=int(r["physical"]),
                completed=int(r["claim"]),
                reason=r["reason"],
                trigger="two_views" if p.get("adapter") == "AgentRapid" else "timer",
                call_overlap=int(times["overlap"]),
                stale_commits=len(times["stale"]),
                inflight_views=times.get("inflight_views"),
                distinct_views=times.get("distinct_views"),
                observed_ms=times.get("response_ms"),
                invalidation_ms=times["invalidation_ms"],
                old_wait_ms=times["old_wait_ms"],
                first_new_command_ms=times["first_new_command_ms"],
                first_new_motion_ms=times.get("first_new_motion_ms"),
                first_new_transfer_ms=motion,
                transfer_under_2s=int(motion < 2000) if motion is not None else None,
                concurrent_frames=sum(v["frames"] for v in proofs) if proofs else None,
                concurrent_intervals=frames if spans else None,
                interval_span_ns=duration or None,
                sampling_fps=round(frames * 1e9 / duration, 3) if duration else None,
            ),
        )
    assert next(observations, None) is None


def report(write=False):
    groups = labels()
    plan = (REPORT / "PLAN.md").read_text()
    all_rows, events, gpu, held = [], [], [], []
    for label in groups:
        data, scores = load(label)
        assert label in plan
        if "samples" in data:
            for where, values in [
                ("main", data),
                ("before_restart", data.get("interruption") or data.get("resumed")),
            ]:
                if not values:
                    continue
                sizes, used, free, work = zip(*values["samples"], strict=True)
                assert len(set(sizes)) == 1 and min(free) > 0
                gpu.append(
                    dict(
                        group=label,
                        segment=where,
                        samples=len(free),
                        total_mib=sizes[0],
                        service_mib=values["memory"]["service_mib"],
                        minimum_free_mib=min(free),
                        peak_used_mib=max(used),
                        median_utilization_percent=median(work),
                    )
                )
        if data["study"]["protocol"]["suite"] == "held":
            for r in scores:
                times = dict(r.get("midcourse", {}))
                stale = times.pop("stale", r.get("stale", []))
                held.append(
                    dict(
                        group=label,
                        layout=r["layout"],
                        words=r["words"],
                        required="/".join(r["key"]),
                        passed=int(r["passed"]),
                        physical=int(r["physical"]),
                        claim=int(r["claim"]),
                        decision=(r.get("amended") or {}).get("scope"),
                        press=(r.get("amended") or {}).get("press"),
                        stale=len(stale),
                        lift_mm=r.get("lift_mm"),
                        hover_mm=r.get("hover_mm"),
                        restore_mm=r.get("restore_mm"),
                        travel_mm=r.get("travel_mm"),
                        remaining_mm=r.get("remaining_mm"),
                        last_step_mm=r.get("last_step_mm"),
                        extra_travel_mm=r.get("extra_travel_mm"),
                        fixed_mm=r.get("fixed_mm"),
                        reason=r["reason"],
                        **times,
                    )
                )
        for row, timing in episodes(data, scores):
            all_rows.append(row)
            if timing is not None:
                events.append(timing)
        print(
            label,
            sum(x["passed"] for x in scores),
            len(scores),
            len(data["study"]["protocol"]["layouts"]),
        )
    ledger("episodes.csv", all_rows, write)
    ledger("conditions.csv", list(conditions(all_rows)), write)
    ledger("pairs.csv", list(pairs(all_rows)), write)
    ledger("interruptions.csv", events, write)
    ledger("memory.csv", gpu, write)
    if held:
        ledger("held.csv", held, write)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertion checks are required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    report(parser.parse_args().write)
