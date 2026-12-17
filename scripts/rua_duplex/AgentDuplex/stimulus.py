"""Only the environment knows whether a second edit will occur."""

if __package__ and __package__.startswith("XPolicyLab."):
    from XPolicyLab.policy.AgentDialog.stimulus import STOP, SWITCH, present as changed
else:
    from rua_dialog.AgentDialog.stimulus import STOP, SWITCH, present as changed

PROMPTS = ("correct", "interrupt")


def present(text, variant, tick):
    if variant not in PROMPTS:
        raise ValueError("Unknown timing experiment")
    value = changed(text, "correct", tick)
    return STOP if variant == "interrupt" and tick >= SWITCH + 2 else value
