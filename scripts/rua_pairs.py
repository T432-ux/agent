"""Descriptive within-case comparisons of binary task outcomes."""

from math import comb


def matched(left, right):
    """Pair by identical, nonempty key sets. No imputation or dropped rows."""
    keys = set(left)
    if not keys or set(right) != keys:
        raise ValueError("Need the same nonempty set of cases")
    table = dict(both=[], lost=[], gained=[], neither=[])
    for key in sorted(keys):
        x, y = left[key], right[key]
        if type(x) is not bool or type(y) is not bool:
            raise TypeError("Only complete binary outcomes may be paired")
        name = ("neither", "gained", "lost", "both")[2 * int(x) + int(y)]
        table[name].append(key)
    a = len(table["lost"])
    b = len(table["gained"])
    m = a + b
    p = min(1.0, 2 * sum(comb(m, k) for k in range(min(a, b) + 1)) / (1 << m))
    return dict(
        n=len(keys),
        left=sum(left.values()),
        right=sum(right.values()),
        counts={k: len(v) for k, v in table.items()},
        difference_pp=round(100 * (b - a) / len(keys), 6),
        discordant=m,
        mcnemar_two_sided=p,
        ids=table,
    )
