"""Mirror the legacy guard around optional drag and lift attributes."""

from functools import wraps
import inspect


def adapt(old):
    if set(inspect.signature(old).parameters).intersection({"drag", "lift"}):
        raise RuntimeError("Expected the new material signature")

    @wraps(old)
    def call(*args, **kw):
        omitted = []
        for key in ("drag", "lift"):
            if key in kw:
                if kw[key] is not None:
                    raise ValueError(f"Cannot represent a nonempty {key} value")
                omitted.append(key)
                del kw[key]
        out = old(*args, **kw)
        if omitted:
            print(
                "[Agent-RUA] PBD omitted empty arguments " + " ".join(omitted),
                flush=True,
            )
        return out

    return call
