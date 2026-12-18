"""Re-run frames and decisions with recorded jobs, never sending network traffic."""

from concurrent.futures import Future


def reproduce(rows, jobs, *, controller=None, planner=None):
    from rua_live.controller import Controller
    from rua_button_veto.panel import packet
    from rua_turns.review import fingerprint
    from rua_pact.planner import decide

    class Replay(controller or Controller):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.revoked = lambda: any(
                e.get("reason")
                in ("Superseded during observation", "Obsolete proposal")
                for e in rows[self.t]["events"]
            )

        def ready(self, job):
            return any(
                e["event"] == "received" and e["role"] == job.role
                for e in rows[self.t]["events"]
            )

        def start(self, role, rgb, scene):
            (job,) = [j for j in jobs if j["tick"] == self.t and j["role"] == role]
            f = Future()
            f.role = role
            if role == "select":
                response = job["response"]
                request, image = packet(rgb, self.instruction, "27b")
                assert (
                    image == response["image_sha256"]
                    and fingerprint(request) == response["request_sha256"]
                )
                f.set_result(response)
            else:
                log = job["responses"]
                num = 0

                def obsolete():
                    nonlocal num
                    num += 1
                    return job["revoked"] and num > len(log)

                result = (planner or decide)(
                    rgb, scene, self.instruction, "27b", log=log, revoked=obsolete
                )
                assert result[1] == log
                f.set_result(result)
            return f

    return Replay
