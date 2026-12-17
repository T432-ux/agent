"""Verify that native successes, partial credit and policy claims cannot be interchanged."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic_ns
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / "scripts"),
    str(ROOT / "scripts/rua_transfer"),
    str(ROOT / "src"),
    str(Path(__file__).resolve().parent),
]
from test_agent_dojo import board, encode  # noqa: E402
from verify_rua_dojo import grade, check_result, check_episode, replay, CAMERAS  # noqa: E402
from rua_dojo.protocol import REV, PINS  # noqa: E402
from rua_dojo.agent import Controller  # noqa: E402
from rua_dojo.intent import packet  # noqa: E402
from rua_revision.checkpoint import spec  # noqa: E402


def observation():
    return dict(
        instruction="Pick up the red object.",
        vision={k: dict(color=board()[0]) for k in CAMERAS},
        state=encode("left", np.zeros(6)) | encode("right", np.zeros(6)),
    )


def abstain(image, items, words, profile):
    sent = monotonic_ns()
    body, h = packet(image, items, words, profile)
    buf = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    return dict(
        sent=sent,
        first=monotonic_ns(),
        end=monotonic_ns(),
        text="X",
        input_tokens=200,
        output_tokens=1,
        request_sha256=sha256(buf).hexdigest(),
        image_sha256=h,
    )


def result():
    return dict(
        eval_time=2,
        success_rate=0.5,
        score=57.5,
        details={
            "0": dict(layout_id=0, success=True, score=1.0),
            "1": dict(layout_id=1, success=False, score=0.15),
        },
    )


class TestOfficialAudit(unittest.TestCase):
    def test_resume_must_keep_both_native_prefix_and_actions(self):
        from verify_rua_dojo import check_resume, digest

        fixed = result()
        plan = dict(
            layouts=["f", "s"], task="example", env="arx_x5", profile="4b", seed=0
        )
        streams = [[dict(tick=0)], [dict(tick=0)]]
        previous = {"0": deepcopy(fixed["details"]["0"])}
        header = dict(
            run_id="run-a",
            task_name="example",
            policy_name="AgentRUA",
            config_name="arx_x5",
            eval_seed=0,
            additional_info="4b",
            abandoned_layout_ids=[],
            unstable_layout_ids=[],
            completed_layout_ids=[0],
            details=previous,
            success_nums=1,
            fail_nums=0,
            total_score=1.0,
        )
        checkpoint = dict(
            source="first",
            before=header,
            count=1,
            interrupted=[],
            official=dict(eval_time=1, success_rate=1.0, score=100.0, details=previous),
            prefix=[digest(streams[0])],
        )
        receipt = dict(run="run-a", parts=["first", "second"], checkpoints=[checkpoint])
        self.assertEqual(check_resume(receipt, plan, fixed, streams)[0]["completed"], 1)
        for change in (
            dict(run_id="other"),
            dict(completed_layout_ids=[1]),
            dict(eval_seed=1),
            dict(success_nums=0),
            dict(unstable_layout_ids=[0]),
            dict(details={}),
        ):
            alternative = deepcopy(receipt)
            alternative["checkpoints"][0]["before"].update(change)
            with self.subTest(change=change), self.assertRaises(AssertionError):
                check_resume(alternative, plan, fixed, streams)
        streams[0][0]["tick"] = 9
        with self.assertRaises(AssertionError):
            check_resume(receipt, plan, fixed, streams)

    def test_order_is_checked_against_measured_colours(self):
        from verify_rua_dojo import colour_order

        cmd = "stack from bottom to top in the order of green, cyan, and blue"
        events = [
            dict(
                event="initial",
                surfaces={"A": {"hue": 122.0}, "B": {"hue": 61.0}, "C": {"hue": 89.0}},
            ),
            dict(event="program", operation="T", order=["B", "C", "A"]),
        ]
        self.assertTrue(colour_order(cmd, events)["matched"])
        events[1]["order"].reverse()
        self.assertFalse(colour_order(cmd, events)["matched"])
        self.assertTrue(colour_order(cmd, events)["available"])
        self.assertIsNone(colour_order("stack the cubes", events))
        self.assertFalse(colour_order(cmd, [])["matched"])

    def test_repeated_layout_or_incorrect_score_is_detected(self):
        for k, v in (
            ("layout_id", 0),
            ("success", True),
            ("score", 1.0),
            ("score", -1.0),
        ):
            r = result()
            r["details"]["1"][k] = v
            with self.subTest(key=k, value=v), self.assertRaises(AssertionError):
                check_result(r)

    def test_do_not_promote_a_development_success(self):
        plan = dict(
            repos=PINS,
            assets=REV,
            control="joint",
            env="arx_x5",
            endpoint=spec("4b"),
            profile="4b",
            task="example",
            seed=0,
            engine="reference-5.1",
            software={"simulator": {"dists": {"isaacsim": "5.1.0.0"}}},
            layouts=["a", "b", "c"],
            development_ids=[0],
        )
        s = grade(plan, result(), [])
        self.assertFalse(s["aligned"])
        self.assertEqual(s["new"]["missing"], [2])
        self.assertEqual(s["dev"]["percent"], 100)
        self.assertEqual(s["new"]["percent"], 0)
        self.assertEqual(s["new"]["score"], 15)
        with self.assertRaises((AssertionError, KeyError)):
            grade(plan | {"engine": "compat-6.0.1"}, result(), [])
        plan["software"]["simulator"]["external_build"] = "6.0.1-local"
        with self.assertRaises(AssertionError):
            grade(plan, result(), [])

    def test_second_conflict_refuses_before_motion(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            obs = observation()
            obs["instruction"] = (
                "Stack from bottom to top in this order: red, spring green, azure."
            )

            def answer(style, text):
                def call(image, items, words, profile):
                    sent = monotonic_ns()
                    body, h = packet(image, items, words, profile, style=style)
                    buf = json.dumps(
                        body, ensure_ascii=False, separators=(",", ":")
                    ).encode()
                    return dict(
                        sent=sent,
                        first=monotonic_ns(),
                        end=monotonic_ns(),
                        text=text,
                        input_tokens=200,
                        output_tokens=4,
                        request_sha256=sha256(buf).hexdigest(),
                        image_sha256=h,
                    )

                return call

            agent = Controller(
                "4b",
                d,
                decide=answer("menu", "T red azure spring-green"),
                reconsider=answer("tags", "TABC"),
            )
            self.assertIsNone(agent.step(obs))
            rows = [json.loads((d / "policy.jsonl").read_bytes())]
            record = check_episode(rows)
            self.assertEqual(record["model_calls"], 2)
            self.assertEqual(record["steps"], 0)
            self.assertEqual(record["terminal"], "stopped")
            replay(d, "4b", rows)
            late = deepcopy(rows)
            late[0]["events"][-2]["response"]["first"] = 0
            with self.assertRaises(AssertionError):
                check_episode(late)

    def test_inference_replay_from_the_public_record(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            agent = Controller("4b", d, decide=abstain)
            self.assertIsNone(agent.step(observation()))
            r = [json.loads((d / "policy.jsonl").read_bytes())]
            self.assertEqual(check_episode(r)["reason"], "Model abstained")
            replay(d, "4b", r)
            for k in ("image_sha256", "request_sha256"):
                change = deepcopy(r)
                change[0]["events"][1]["response"][k] = "a" * 64
                with self.subTest(key=k), self.assertRaises(AssertionError):
                    replay(d, "4b", change)
            r[0]["state"]["hidden_target"] = [0]
            with self.assertRaises(AssertionError):
                check_episode(r)
