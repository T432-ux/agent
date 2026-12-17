"""Test menu completeness and the mapping from display codes to physical outcomes."""

from itertools import permutations
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / k) for k in ("tests", "scripts")]
from test_agent_compose import setup  # noqa: E402
from rua_anchor.binding import decode, reconcile  # noqa: E402
from rua_choices import visual  # noqa: E402
from rua_effects import constraints  # noqa: E402
from rua_options.actions import expand, options, sequence, slate  # noqa: E402


class MenuTests(unittest.TestCase):
    def test_every_shortest_action_across_all_orientations(self):
        for state in permutations(range(3), 2):
            b = setup(state)
            opts = options(b)
            self.assertEqual(sorted(len(p.moves) for p in opts), [1, 1, 2, 2, 3, 3])
            self.assertEqual(
                {p.final for p in opts}, set(permutations(range(3), 2)) - {state}
            )
            self.assertEqual(len({p.moves for p in opts}), len(opts))
            for j, p in enumerate(opts):
                at = state
                for m in p.moves:
                    self.assertNotIn(m.destination, at)
                    at = m.apply(at)
                self.assertEqual(at, p.final)
                for k in ("-", "EJ", "FK"):
                    raw = f"{j + 1} {k}"
                    text = expand(b, raw, inverse=False)
                    choice = decode(b, text)
                    self.assertEqual(choice.moves, p.moves)
                    key = str(len(opts) - j) + " " + k
                    self.assertEqual(visual.reordered(b, key), text)
                    other = visual.describe(b, key, "reverse")
                    self.assertIsNone(reconcile(b, choice, other)[1])
                    for label, q in slate(b, inverse=True).items():
                        inv = visual.describe(b, label + " " + k, "outcome")
                        ok = q.final == p.final and (not q.moves or q.moves == p.moves)
                        self.assertEqual(reconcile(b, choice, inv)[1] is None, ok)
                    outcome = constraints.name(state, p.final)
                    rule = next(
                        r
                        for r, v in constraints.schedules(b).items()
                        if v == text.splitlines()[1][8:]
                    )
                    self.assertEqual(
                        other,
                        constraints.reading(
                            b, rule, outcome + "\nOrder: " + sequence(p.moves)
                        ),
                    )

    def test_no_silent_truncation_or_extra_button(self):
        self.assertFalse(options(setup((0, 1, 2), 4)))
        b = setup()
        b.switches = {}
        for code in ("9 -", "5 EJ", "5 - 0", "X EJ", "0 -"):
            with self.assertRaises(ValueError):
                expand(b, code, inverse=False)
        self.assertEqual(expand(b, "X", inverse=False), "STOP")
        self.assertEqual(visual.describe(b, "X", "reverse"), "STOP")
        self.assertEqual(visual.describe(b, "X", "outcome"), "STOP")
        self.assertTrue(all(len(o.moves) == 1 for o in options(setup((0,), 6))))

    def test_same_destination_alone_never_authorizes_extra_pulses(self):
        b = setup()
        choice = decode(b, expand(b, "5 FJ", inverse=False))
        for signal in ("EJ", "-", "FK"):
            other = visual.describe(b, "1 " + signal, "reverse")
            self.assertIsNotNone(reconcile(b, choice, other)[1])
        self.assertIsNotNone(
            reconcile(b, choice, visual.describe(b, "1 FJ", "reverse"))[1]
        )
        self.assertIsNone(
            reconcile(b, choice, visual.describe(b, "2 FJ", "reverse"))[1]
        )
