"""Keep every proposal unchanged. Send the aperture the preview actually used."""

import math
import numpy as np

from rua_glide.controller import Controller as Original
from rua_glide.route import GRIP
from rua_span.actuator import OPEN, scalar
from rua_dojo.arm import SIDES


class Controller(Original):
    def run(self, obs):
        session = super().run(obs)
        try:
            command = next(session)
        except StopIteration:
            return
        selected = self.notes[0]["response"]["text"]
        while True:
            if selected == "P":
                # The unchanged arm holds its last observed setpoint. Correct only
                # the measured trajectory's explicit planar-contact command.
                for side in SIDES:
                    k = side + "_ee_joint_state"
                    if math.isclose(
                        float(command[k][0]), GRIP, rel_tol=0.0, abs_tol=1e-10
                    ):
                        command[k] = np.array([scalar(GRIP * OPEN)])
            obs = yield command
            try:
                command = session.send(obs)
            except StopIteration:
                return
