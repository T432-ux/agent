"""Offline regression checks. Run with python -B -S scripts/rua_board/check.py."""

from __future__ import annotations

import csv
import hashlib
import http.client
import io
import json
import tempfile
import threading
import unittest
from collections import Counter
from http.server import ThreadingHTTPServer
from pathlib import Path

from archive import Archive
from collect import collect
from diagnose import audit
from native import Native
from prepare import rows
from score import DEFAULT, FIELDS, evaluate, template
from serve import PROBE, Board, Handler, byte_range


class Scores(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot = json.loads(DEFAULT.read_bytes())
        cls.template = template(cls.snapshot)
        cls.rows = list(csv.DictReader(io.StringIO(cls.template)))

    def populated(self):
        return [
            dict(
                r,
                seed="2",
                policy_sha256="a" * 64,
                protocol_sha256="b" * 64,
                layout_sha256=hashlib.sha256(str(i).encode()).hexdigest(),
                success="0",
                score_01=".1",
            )
            for i, r in enumerate(self.rows)
        ]

    def calculate(self, values):
        out = io.StringIO(newline="")
        w = csv.DictWriter(out, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(values)
        return evaluate(out.getvalue(), self.snapshot)

    def test_template_and_sparse_input(self):
        n = Counter(r["task"] for r in self.rows)
        self.assertEqual(len(n), 46)
        self.assertEqual(Counter(n.values()), Counter({25: 24, 50: 22}))
        self.assertNotIn("general_pickup", n)
        empty = evaluate(self.template, self.snapshot)
        self.assertEqual(empty, evaluate("\ufeff" + self.template, self.snapshot))
        self.assertEqual(empty["observed"], 0)
        self.assertIsNone(empty["gaps"])
        missing = self.calculate(self.populated()[:-1])
        self.assertFalse(missing["complete"])
        self.assertEqual((len(missing["tasks"]), len(missing["dimensions"])), (33, 3))
        self.assertIsNone(missing["average"])
        self.assertIsNone(missing["gaps"])

    def test_native_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            layout = folder / "layouts"
            (layout / "0").mkdir(parents=True)
            results = folder / "results"
            policy, protocol = folder / "policy", folder / "protocol"
            policy.write_bytes(b"controller")
            protocol.write_bytes(b"test fixture")
            args = (results, layout, "OurAgent", 0, policy, protocol)
            task = "stack_blocks"
            root = results / task / "OurAgent" / "arx_x5" / "0_model"
            path = root / "first" / "_result.json"
            path.parent.mkdir(parents=True)
            entries = {}
            for n in reversed(range(26)):
                label = 50 + n
                entries[str(n)] = {
                    "layout_id": label,
                    "success": n == 2,
                    "score": 1 if n == 2 else 0.15,
                }
                (layout / "0" / f"{task}_{label}.json").write_text(str(label))
            path.write_text(json.dumps({"details": entries}))
            content, result = collect(*args)
            self.assertEqual(result["observed"], 25)
            self.assertIsNone(result["gaps"])
            self.assertEqual(result["sources"][task]["extra"], 1)
            self.assertEqual(result["sources"][task]["layouts"], list(range(50, 75)))
            selected = [
                r for r in csv.DictReader(io.StringIO(content)) if r["task"] == task
            ]
            self.assertEqual(selected[2]["success"], "1")
            self.assertEqual(
                selected[2]["layout_sha256"], hashlib.sha256(b"52").hexdigest()
            )
            second = root / "second" / "_result.json"
            second.parent.mkdir()
            second.write_bytes(path.read_bytes())
            with self.assertRaisesRegex(ValueError, "More than one"):
                collect(*args)
            second.unlink()
            entries["0"]["layout_id"] = 51
            path.write_text(json.dumps({"details": entries}))
            with self.assertRaisesRegex(ValueError, "Duplicate layout"):
                collect(*args)
            path.write_text('{"details": {}, "details": {}}')
            with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
                collect(*args)

    def test_macro_averages_with_partial_credit(self):
        # Synthetic fixture. All four dimensions have different sizes.
        values = self.populated()
        for r in values:
            if r["task"].endswith("_random"):
                r.update(success="1", score_01="1")
        result = self.calculate(values)
        self.assertTrue(result["complete"])
        self.assertEqual(
            result["dimensions"]["Generalization"], {"score": 55, "sr": 50}
        )
        self.assertEqual(result["average"], {"score": 21.25, "sr": 12.5})
        self.assertEqual(
            result["gaps"]["HERON-WorldRUA"]["average"],
            {"score": 64.62, "sr_pp": 70.31},
        )
        self.assertEqual(result["gaps"]["HexaShell"]["average"]["score"], 68.55)

    def test_strict_inputs(self):
        good = self.populated()[:2]
        self.assertEqual(self.calculate(good)["observed"], 2)
        for field, wrong in (
            ("attempt", "2"),
            ("slot", "0"),
            ("scope", "held_exchange"),
            ("task", "general_pickup"),
            ("task", "unknown"),
            ("layout_sha256", good[0]["layout_sha256"]),
            ("policy_sha256", "d" * 64),
            ("protocol_sha256", "f" * 64),
            ("seed", "0"),
            ("success", "true"),
            ("score_01", "NaN"),
            ("score_01", "1.1"),
            ("score_01", "-1"),
            ("score_01", "100"),
            ("score_01", ""),
            ("seed", "-1"),
        ):
            with self.subTest(field=field, wrong=wrong), self.assertRaises(ValueError):
                self.calculate([good[0], {**good[1], field: wrong}])
        with self.assertRaises(ValueError):
            evaluate("task,success\nfoo,1", self.snapshot)

    def test_reference_recomputed(self):
        for model, item in self.snapshot["models"].items():
            sums = {}
            self.assertEqual(len(item["tasks"]), 46)
            for name, p in self.snapshot["tasks"].items():
                if p["group"] == "Open":
                    continue
                pair = [item["tasks"][name]]
                if "random" in p:
                    pair.append(item["tasks"][name + "_random"])
                for i in (0, 1):
                    sums.setdefault((p["group"], i), []).append(
                        sum(x[i] for x in pair) / len(pair)
                    )
            for i in (0, 1):
                averages = [
                    sum(v) / len(v) for (_, index), v in sums.items() if index == i
                ]
                overall = sum(averages) / 4
                self.assertAlmostEqual(
                    item["dimensions"]["average"][i], overall, delta=0.012, msg=model
                )


class ArchiveTests(unittest.TestCase):
    def test_independent_hold_probe(self):
        traces = {}
        signatures = {}
        first, closed = Counter(), Counter()
        for r in rows(PROBE / "measurements.csv"):
            pair = (r["item"], r["yaw_rad"])
            trace = (*pair, r["condition"])
            signatures.setdefault(pair, set()).add(r["start_sha256"])
            traces.setdefault(trace, []).append(r)
            self.assertEqual(int(r["gap_guard"]), int(float(r["gap_mm"]) < 16))
            self.assertEqual(int(r["down_4mm"]), int(float(r["down_mm"]) >= 4))
        self.assertEqual(len(traces), 36)
        self.assertEqual(sorted(map(len, signatures.values())), [1] * 6)
        for (obj, yaw, condition), samples in traces.items():
            self.assertEqual([int(r["ms"]) for r in samples], list(range(0, 301, 50)))
            label = int(float(yaw) > 0)
            self.assertTrue((PROBE / f"wrist/{obj}-{label}-{condition}.jpg").is_file())
            first[next((r["ms"] for r in samples if int(r["down_4mm"])), None)] += 1
            closed[next((r["ms"] for r in samples if int(r["gap_guard"])), None)] += 1
        self.assertEqual(first, {"50": 18, None: 18})
        self.assertEqual(closed, {"150": 6, "200": 12, None: 18})

    def test_stage6_audit(self):
        info = audit()
        c = info["stage6"]
        self.assertEqual((c["n"], c["groups"], c["distinct_layouts"]), (217, 28, 95))
        self.assertEqual((c["special"], c["open"], c["core"]), (136, 20, 61))
        self.assertEqual(
            (c["first"], c["first_failed"], c["unverified_first_placement"]),
            (27, 23, 17),
        )
        self.assertEqual(
            [len(v) for v in info["failure_groups"].values()], [8, 7, 5, 2, 1]
        )
        self.assertEqual(
            [
                info[k]
                for k in (
                    "improved",
                    "identical_readbacks_when_improved",
                    "improved_unique_wordings",
                )
            ],
            [8, 8, 4],
        )
        self.assertEqual([t["n"] for t in info["timings"].values()], [29, 27, 20])

    def test_matched_replay(self):
        archive = Archive()
        pairs = audit()["pairs"]
        self.assertEqual([int(x["layout"]) for x in pairs], list(range(20)))
        for pair in pairs:
            for key, side in (("before", "prior"), ("after", "revised")):
                ident = pair[key]
                r = archive.index[ident]
                self.assertEqual(r["layout_sha256"], pair["layout_sha256"])
                self.assertEqual(r["words"], pair["words"])
                self.assertEqual(r["strict"], pair[side + "_strict"])
                trace = archive.trace(ident)
                change = next(c for c in trace["changes"] if c["generation"] > 0)
                self.assertEqual(change["words"], pair["words"])
                self.assertTrue(0 < change["step"] < r["frames"])
                self.assertFalse(trace["series"][change["step"] - 1]["sent"])

    def test_traces_and_amendment(self):
        archive = Archive()
        lengths = Counter()
        n = 0
        for ident, row in archive.index.items():
            trace = archive.trace(ident)
            s = trace["series"]
            n += len(s)
            lengths[int(row["frames"]) - len(s)] += 1
            self.assertEqual(sum(r["sent"] for r in s), int(row["commands"]), ident)
            for item in s:
                if item["sent"]:
                    self.assertEqual(item["proposed"], item["candidate"])
                if item["applied_ms"] is not None:
                    self.assertTrue(item["sent"])
                    self.assertGreaterEqual(item["applied_ms"], item["committed_ms"])
        self.assertEqual(n, 39117)
        self.assertEqual(lengths, Counter({0: 170, 1: 47}))
        log = archive.trace("clarified-held-27b.25")
        self.assertFalse(log["series"][72]["sent"])
        self.assertTrue(log["series"][73]["sent"])
        self.assertEqual(
            next(e["step"] for e in log["changes"] if e["generation"] == 1), 73
        )
        self.assertEqual(
            archive.index["clarified-held-27b.2"]["timing"]["first_hold_ms"], "237.226"
        )
        self.assertEqual(
            archive.index["clarified-held-27b.24"]["timing"]["first_hold_ms"], ""
        )

    def test_media_range(self):
        for spec, expected in (
            (None, (0, 9)),
            ("bytes=2-4", (2, 4)),
            ("bytes=6-", (6, 9)),
            ("bytes=2-21", (2, 9)),
            ("bytes=-4", (6, 9)),
        ):
            self.assertEqual(byte_range(spec, 10), expected)
        for bad in (
            "bytes=1-0",
            "bytes=-0",
            "bytes=10-",
            "bytes=1-3,4-5",
            "x",
            "bytes=-",
        ):
            with self.assertRaises(ValueError):
                byte_range(bad, 10)

    def test_adapter_is_simulation_only(self):
        backend = Native(None, "", {"stack_blocks"})
        listed = backend._remember(
            {
                "runs": [
                    {
                        "name": "run_a",
                        "task": "stack_blocks",
                        "url": "https://example.invalid/",
                    },
                    {"name": "run_b", "robot": "fr3", "task": "stack_blocks"},
                    {"name": "run_c", "kind": "urai", "task": "stack_blocks"},
                    {"name": "..", "task": "stack_blocks"},
                    {"name": "internal", "task": "other"},
                ]
            }
        )
        self.assertEqual(
            listed, [{"name": "run_a", "task": "stack_blocks", "url": "/s/run_a/"}]
        )
        for payload in (
            {"robot": "fr3"},
            {"task": "other"},
            {"task": "stack_blocks", "robot": "x"},
            {"task": "stack_blocks", "layout": True},
        ):
            with self.assertRaises(ValueError):
                backend.dispatch("/api/start", "", payload)
        for path in (
            "/s/run_a/api/go_on",
            "/api/robot",
            "/s/run_a/api/shell",
            "/s/run_a/api/pass",
        ):
            with self.assertRaises(KeyError):
                backend.dispatch(path, "", {})


class LocalHTTP(unittest.TestCase):
    def test_read_only_and_bad_origins(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.board = Board()
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def request(path, method="GET", headers=None, data=None):
                conn = http.client.HTTPConnection(
                    "127.0.0.1", server.server_port, timeout=5
                )
                try:
                    conn.request(method, path, data, headers or {})
                    response = conn.getresponse()
                    result = response.read()
                    self.assertNotIn(
                        "'unsafe-eval'", response.headers["Content-Security-Policy"]
                    )
                    return response.status, result
                finally:
                    conn.close()

            try:
                self.assertEqual(
                    request("/", headers={"Host": "foreign.invalid"})[0], 403
                )
                for path in (
                    "/ui/../serve.py",
                    "/.git/config",
                    "/work/unknown",
                    "/ui/../../README.md",
                    "/probe/../README.md",
                    "/probe/green-0-fake.jpg",
                ):
                    self.assertEqual(request(path)[0], 404)
                for path in (
                    "/",
                    "/ui/mark.svg",
                    "/ui/credits.html",
                    "/work/probe",
                    "/probe/measurements.csv",
                    "/probe/green-0-slip.jpg",
                    "/license/notice",
                    "/license/skyrua",
                    "/license/robodojo",
                ):
                    self.assertEqual(request(path)[0], 200, path)
                headers = {
                    "Origin": f"http://127.0.0.1:{server.server_port}",
                    "Content-Type": "application/json",
                }
                for bad in (
                    {},
                    {**headers, "Origin": "https://foreign.invalid"},
                    {**headers, "Content-Type": "text/plain"},
                ):
                    self.assertEqual(request("/work/start", "POST", bad, "{}")[0], 403)
                csv_data = request("/work/template.csv")[1].decode("utf-8-sig")
                rep = request(
                    "/work/compare", "POST", headers, json.dumps({"csv": csv_data})
                )
                self.assertEqual(rep[0], 200)
                self.assertIsNone(json.loads(rep[1])["average"])
                self.assertEqual(
                    request("/work/start", "POST", headers, '{"task":"unknown"}')[0],
                    400,
                )
                row = next(r for r in server.board.archive.index.values() if r["views"])
                uri = f"/media/{row['id']}/{row['views'][0]}.mp4"
                self.assertEqual(
                    request(uri, headers={"Range": "bytes=4-7"}), (206, b"ftyp")
                )
                self.assertEqual(
                    request(uri, headers={"Range": "bytes=0-1,3-4"})[0], 416
                )
            finally:
                server.shutdown()
                thread.join()
                server.board.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
