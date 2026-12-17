"""Summarize pixel motions without model or camera dependencies."""


def reduce(samples):
    trend = []
    for sample in samples:
        a, b = sample["left"], -sample["right"]
        x, y = sample["confidence"]
        if max(x, y) < 0.32:
            trend.append(None)
        elif abs(a - b) <= 10:
            trend.append(-(a + b))
        else:
            trend.append(-2 * (a if x > y else b))
    return dict(samples=samples, gaps=trend)


def opinion(trace):
    if any(k is None for k in trace["gaps"]):
        return "X"
    change = sum(trace["gaps"])
    return "C" if change < -12 else "O" if change > 12 else "S"
