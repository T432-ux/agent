"""Operation labels, evaluator-only context, and strict same-request checks."""

import copy
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / k) for k in ("scripts", "src")]
from probe_rua_request import audit, schedule, MODES, questions, score, sha  # noqa:E402
from rua_request.menu import packet  # noqa:E402
from rua_panel.menu import packet as previous  # noqa:E402


class TestRouting(unittest.TestCase):
    def test_packet_control(self):
        words = "Cancel. Do not lift the object."
        rgb = np.zeros((480, 640, 3), np.uint8)
        a = packet(rgb, words, "27b", "panel")
        self.assertEqual(a, previous(rgb, words, "27b"))
        b = packet(rgb, words, "27b", "intent")
        c = packet(None, words, "27b", "text")
        self.assertEqual(b[1], a[1])
        self.assertEqual(b[0]["messages"][1], a[0]["messages"][1])
        self.assertIsNone(c[1])
        self.assertEqual(b[0]["messages"][1]["content"].pop(0)["type"], "image_url")
        self.assertEqual(b[0], c[0])
        self.assertEqual(sha(b[0]), sha(c[0]))
        self.assertEqual(
            c[0]["messages"][1]["content"], [dict(type="text", text=words)]
        )
        with self.assertRaises(ValueError):
            packet(rgb, words, "27b", "guess")

    def test_counterfactual_pairs_and_order(self):
        rows = questions()
        self.assertEqual(len(rows), 103)
        self.assertEqual(
            len({r["context"] for r in rows if r["group"] == "ordinary"}), 39
        )
        for key in "HSPK":
            choices = [
                r for r in rows if r["group"] == "changes" and r["context"] == key
            ]
            self.assertEqual(
                [r["words"] for r in choices[:8]], [r["words"] for r in choices[8:]]
            )
            self.assertEqual(sum(r["expected"] == "X" for r in choices), 8)
        pairs = schedule()
        self.assertEqual(len(pairs), 309)
        self.assertEqual(
            set(map(tuple, pairs)), {(i, m) for i in range(103) for m in MODES}
        )
        for i in range(0, len(pairs), 3):
            self.assertEqual(len({j for j, m in pairs[i : i + 3]}), 1)
        self.assertEqual(103, sum(m == "text" for j, m in pairs))

    def test_cost_of_wrong_actions_includes_overreach(self):
        variants = [("X", "K"), ("P", "P"), ("K", "H"), ("S", "X")]
        plan = {
            "design": {
                "cases": [dict(expected=x, group="probe") for x, _ in variants],
                "order": [],
            },
            "inputs": [],
        }
        rows = []
        for i, (_, answer) in enumerate(variants):
            requests = {}
            for mode in MODES:
                t = 10 * len(rows) + 100
                pic = None if mode == "text" else "a"
                body = sha([i, mode])
                requests[mode] = dict(body=body, image=pic)
                plan["design"]["order"].append([i, mode])
                rows.append(
                    dict(
                        index=i,
                        mode=mode,
                        build=12,
                        response=dict(
                            text=answer,
                            input_tokens=111,
                            output_tokens=2,
                            sent=t,
                            first=t + 1,
                            end=t + 2,
                            image_sha256=pic,
                            request_sha256=body,
                        ),
                    )
                )
            plan["inputs"].append(dict(requests=requests))
        data = score(plan, rows)
        for mode in MODES:
            v = data["probe"][mode]
            self.assertEqual(
                [v[k] for k in ("correct", "overreach", "wrong_tool", "missed")],
                [1] * 4,
            )
        for field, bad in [
            ("text", "PH"),
            ("end", 50),
            ("image_sha256", None),
            ("request_sha256", "wrong"),
        ]:
            row = copy.deepcopy(rows[0])
            row["response"][field] = bad
            with self.assertRaises(AssertionError):
                audit(plan, 0, row)
        with self.assertRaises(AssertionError):
            score(plan, rows[1:])
