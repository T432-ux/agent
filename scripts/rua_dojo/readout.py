"""Optional camera-derived swatches for the public action interface."""

# Uniform points on the HSV circle. A name is a rendering of a measurement,
# not a simulator label. Do not index this table by task or object identity.
WHEEL = (
    "red",
    "orange",
    "yellow",
    "chartreuse",
    "green",
    "spring green",
    "cyan",
    "azure",
    "blue",
    "violet",
    "magenta",
    "rose",
)


def swatch(hue):
    return WHEEL[int((hue + 7.5) // 15) % len(WHEEL)]


def legend(items):
    return (
        "Camera estimates, check with the picture: "
        + ", ".join(f"{key} {swatch(item.hue)}" for key, item in items.items())
        + "."
    )
