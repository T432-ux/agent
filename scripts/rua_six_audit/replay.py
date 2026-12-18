"""Run every public controller step again, offline, using the exact model receipts."""

from collections import deque
import json
from pathlib import Path
import sys
from unittest.mock import patch


def replay(
    folder,
    rows,
    *,
    revoked=False,
    controller=None,
    planner=None,
    jobs=None,
    forms=False,
    sense=False,
    margins=False,
    revised=False,
    transit=False,
    clarified=False,
):
    here = Path(__file__).resolve().parents[1]
    sys.path[:0] = [
        str(f)
        for f in (here / "rua_stream", here / "rua_transfer", here.parent / "src")
    ]
    import cv2
    import numpy as np
    from rua_button_veto.panel import packet
    from rua_dojo.agent import serial
    from rua_guarded.controller import Controller
    from rua_pact.planner import decide
    from rua_panel.menu import key_packet
    from rua_pulse.review import request as scope_request
    from rua_surface.menu import packet as grasp
    from rua_survey.selection import packet as identify
    from rua_turns.review import fingerprint
    from verify_rua_dojo import CAMERAS

    cv2.setNumThreads(1)
    if jobs is not None:
        from .live_replay import reproduce

        policy = reproduce(rows, jobs, controller=controller, planner=planner)
    else:
        policy = controller or Controller
    reader = planner or decide
    menu = deque()
    readings = deque()
    reviews = deque()
    for row in rows:
        for ev in row["events"]:
            if jobs is not None and ev["event"] in ("readings", "select"):
                continue
            if ev["event"] == "readings":
                readings.append(ev["responses"])
            elif "response" in ev:
                menu.append((ev["event"], ev["response"]))
    revoked_here = False

    def answer(kind, pair):
        body, image_id = pair
        label, reply = menu.popleft()
        assert label == kind and reply["image_sha256"] == image_id
        assert fingerprint(body) == reply["request_sha256"]
        if kind == "keys" and "review" in reply:
            reply = dict(reply)
            reviews.append(reply.pop("review"))
            reply["text"] = reply.pop("proposal")
        return reply

    def review(*args):
        response = reviews.popleft()
        assert response["request_sha256"] == fingerprint(scope_request(*args))
        return response

    def interpret(rgb, board, words, model, *, revoked):
        nonlocal revoked_here
        log = readings.popleft()
        completed = 0

        def changed():
            nonlocal completed, revoked_here
            if completed == len(log) and revoked_after:
                revoked_here = True
                return True
            completed += 1
            return False

        plan, used = reader(rgb, board, words, model, log=log, revoked=changed)
        assert used == log
        revoked_here = revoked_after
        return plan, used

    revoked_after = revoked and any(
        e["event"] == "review_revoked" for r in rows for e in r["events"]
    )
    assert revoked or not any(
        e["event"] == "review_revoked" for r in rows for e in r["events"]
    )

    def canonical(events):
        return [{k: v for k, v in e.items() if k != "elapsed_ms"} for e in events]

    class Reproduction(policy):
        def signal(self):
            # Midcourse's outbound notification is not a replay input.
            pass

        def interpret(self, *args):
            from concurrent.futures import Future

            if clarified:
                assert transit
                from rua_clarified import readback

                args = args[1:]
            elif transit:
                from rua_transit import readback

                args = args[1:]
            elif revised:
                from rua_revised import readback

                args = args[1:]
            else:
                from rua_midcourse import readback

            pending = Future()
            receipts = [
                e["receipt"]
                for r in rows
                for e in r["events"]
                if e["event"] == "amendment"
            ]
            if receipts:
                (receipt,) = receipts
                pending.set_result(readback.decide(*args, log=receipt))
            return pending

        def available(self, answer):
            return any(e["event"] == "amendment" for e in rows[self.t]["events"])

        def sample(self, obs):
            assert obs["vision"] and rows[self.t]["saved"]
            self.snapshots.add(self.t)

        def record(self, row):
            actual = json.loads(json.dumps(row, default=serial, allow_nan=False))
            expected = rows[self.t]
            for k in (
                "tick",
                "phase",
                "instruction",
                "saved",
                "state",
                "action",
                "terminal",
            ):
                assert actual[k] == expected[k], (folder, self.t, k)
            assert canonical(actual["events"]) == canonical(expected["events"]), (
                folder,
                self.t,
                "events",
                canonical(actual["events"])[:1],
            )
            if expected["saved"]:
                assert actual["images"] == expected["images"], (folder, self.t, "RGB")

    extra = {}
    if sense:
        from rua_terms.selector import packet
        from rua_sense.intent import decide as sense_reader
        from rua_grounding import boxes
        from rua_facets import regions

        reader = sense_reader
        extra.update(
            ground=lambda *a: answer("ground", regions.packet(*a)),
            single=lambda *a: answer("single", boxes.packet(*a)),
        )
    if margins:
        from rua_margins.detail import packet as panel

        extra.update(inspect_tiles=lambda *a: answer("tiles", panel(*a)))
    if forms:
        from rua_forms.menu import detail_packet, set_packet

        extra.update(
            detail=lambda *a: answer("detail", detail_packet(*a)),
            grouping=lambda *a: answer("grouping", set_packet(*a)),
        )
    with patch("socket.socket.connect", side_effect=AssertionError("Offline replay")):
        robot = Reproduction(
            "27b",
            folder,
            revoked=lambda: revoked_here,
            read_request=interpret if jobs is None else reader,
            select=lambda *a: answer("select", packet(*a)),
            choose_controls=lambda *a: answer("keys", key_packet(*a)),
            review_scope=review,
            identify=lambda *a: answer("decision", identify(*a)),
            decide=lambda *a: answer("decision", grasp(*a)),
            reconsider=lambda *a: answer("review", grasp(*a, style="review")),
            **extra,
        )
        paths = set()
        for row in rows:
            vision = {}
            if row["saved"]:
                path = folder / f"rgb-{row['tick']:04d}.npz"
                paths.add(path)
                with np.load(path, allow_pickle=False) as stored:
                    assert set(stored.files) == CAMERAS
                    for k in CAMERAS:
                        image = stored[k]
                        assert image.shape == (480, 640, 3) and image.dtype == np.uint8
                        vision[k] = {"color": image}
            robot.step(
                dict(instruction=row["instruction"], state=row["state"], vision=vision)
            )
        assert not readings and not menu and not reviews
        assert paths == set(folder.glob("rgb-*.npz"))
