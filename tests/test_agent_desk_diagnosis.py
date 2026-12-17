from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import analyze_rua_desk as menu  # noqa: E402


def row(moved=False, success=False, claim=False, wrong=False):
    return dict(
        moved=moved,
        complete=success and claim and not wrong,
        native=success,
        stable=success,
        confirmed=claim,
        wrong_motion=wrong,
        false_confirmation=claim and not success,
        ever=success,
        first_action_ms=1.5 if moved else None,
        language="move the object",
        route="A" if moved else "AX",
        text=["A", "GAB" if moved else "X"],
        pilot=False,
    )


class PairedInterfaceTests(unittest.TestCase):
    def test_no_movement_is_not_a_new_success(self):
        a = row()
        b = row(True)
        c = row(True, True, True)
        d = row(True, False, True)
        inputs = [a, a, a, a, a, b, c]
        outputs = [a, b, c, d, row(True, True, False), c, dict(b, first_action_ms=1.0)]
        keys = [("suite", i, 0) for i in range(len(inputs))]
        result = menu.transitions(dict(zip(keys, inputs)), dict(zip(keys, outputs)))
        self.assertEqual(
            result["matrix"]["before"],
            dict(before=1, stopped=1, strict=1, false_confirmation=1, native_only=1),
        )
        self.assertEqual(result["gains"], [list(keys[2]), list(keys[5])])
        self.assertEqual(len(result["before"]), 5)
        x = result["common_first_action_ms"]
        self.assertEqual(x["original"]["n"], 2)
        self.assertEqual(x["paired_change"]["p50"], -0.25)
        self.assertTrue(result["before"][3]["false"])

    def test_no_omitted_cases_or_changed_instructions(self):
        key = ("suite", 2, 1)
        with self.assertRaises(ValueError):
            menu.transitions({key: row()}, {})
        with self.assertRaises(ValueError):
            menu.transitions({}, {})
        for change in (dict(language="other"), dict(pilot=True)):
            with self.subTest(change=change), self.assertRaises(AssertionError):
                menu.transitions({key: row()}, {key: row() | change})

    def test_development_controls_have_all_physical_metrics(self):
        ref = menu.base.REPORT
        tables = []
        for path in (ref, ref / "desk"):
            rows = menu.base.read(path / "summary.json")["batches"]["27b-dev"]["rows"]
            tables.append({(r["suite"], r["index"], r["state"]): r for r in rows})
        pair = menu.paired(*tables)
        diag = menu.panel(*tables, pair)
        self.assertEqual(diag["original"]["complete"], 9)
        self.assertEqual(diag["measured"]["complete"], 18)
        self.assertEqual(
            diag["transitions"]["common_first_action_ms"]["original"]["n"], 10
        )
        pair["complete"]["right"] -= 1
        with self.assertRaises(AssertionError):
            menu.panel(*tables, pair)
