import copy
import unittest

from gpt_g1.gripper_test import (CheckFailed, TARGETS, RIGHT_TOPIC, validate_state,
                                 validate_publish_result, validate_step, validate_stationary_span)


def good_state():
    messages = {}
    for side in ("left", "right"):
        messages[side] = {"type": 2, "controlled": True, "name": [f"{side}_gripper_joint1"],
                          "end_state": [{"position": 120., "enable": True, "status": 0}]}
    messages["body"] = {"right_end_model": "omnipicker", "left_end_model": "omnipicker",
                        "right_end_error": 0, "left_end_error": 0, "right_arm_error": 0, "left_arm_error": 0,
                        "waist_error": 0, "lift_error": 0, "chassis_error": 0,
                        "neck_error": 4294967295, "left_arm_estop": False, "right_arm_estop": False}
    messages["arms"] = {"name": [f"joint{i}" for i in range(14)], "position": [0.] * 14}
    for name in ("head", "waist"):
        messages[name] = {"name": ["pitch", "joint_lift_body"],
                          "motor_states": [{"position": .2, "enable": True, "err_code": 0}] * 2}
    return {name: {"message": message, "age_s": .01, "advance_age_s": .01,
                   "distinct_stamps": 10, "regressions": 0} for name, message in messages.items()}


class GripperCheckTests(unittest.TestCase):
    def test_fixed_right_only_small_cycle(self):
        self.assertEqual(RIGHT_TOPIC, "/wbc/right_ee_command")
        self.assertEqual(TARGETS[-1], 1.)
        self.assertEqual(min(TARGETS), .97)
        self.assertTrue(all(abs(a-b) < .011 for a,b in zip((1.,)+TARGETS, TARGETS)))

    def test_good_feedback(self):
        s=good_state()
        validate_state(s, copy.deepcopy(s))

    def test_stale_or_repeated_source_rejected(self):
        for key in ("age_s", "advance_age_s"):
            s=good_state(); s["right"][key]=.5
            with self.assertRaises(CheckFailed): validate_state(s)

    def test_missing_motor_enable_rejected(self):
        s=good_state(); del s["right"]["message"]["end_state"][0]["enable"]
        with self.assertRaises(CheckFailed): validate_state(s)

    def test_fault_or_estop_rejected(self):
        for key,value in (("right_end_error",1),("right_arm_estop",True)):
            s=good_state(); s["body"]["message"][key]=value
            with self.assertRaises(CheckFailed): validate_state(s)

    def test_other_actuator_movement_does_not_gate_right_gripper(self):
        baseline=good_state(); s=copy.deepcopy(baseline)
        s["left"]["message"]["end_state"][0]["position"]=110
        s["arms"]["message"]["position"][0]=.01
        s["body"]["message"]["neck_error"]=0
        validate_state(s, baseline)

    def test_unrelated_alarms_are_retained_without_blocking(self):
        s = good_state()
        s["body"]["message"].update(chassis_error=4097, left_end_error=1,
                                     left_arm_error=1, waist_error=1, lift_error=1)
        original = copy.deepcopy(s)
        validate_state(s, original)
        self.assertEqual(s, original)

    def test_other_actuator_feedback_is_not_required(self):
        s = good_state()
        for name in ("left", "arms", "head", "waist"):
            del s[name]
        validate_state(s)

    def test_excursion_and_nonfinite_rejected(self):
        for value in (100., float("nan")):
            baseline=good_state(); s=copy.deepcopy(baseline)
            s["right"]["message"]["end_state"][0]["position"]=value
            with self.assertRaises(CheckFailed): validate_state(s, baseline)

    def test_visible_cycle_uses_its_right_gripper_feedback_range(self):
        baseline = good_state(); s = copy.deepcopy(baseline)
        s["right"]["message"]["end_state"][0]["position"] = 50
        validate_state(s, baseline, (20, 120.5))
        with self.assertRaises(CheckFailed): validate_state(s, baseline)
        s["left"]["message"]["end_state"][0]["position"] = 110
        validate_state(s, baseline, (20, 120.5))

    def test_native_publish_failure_does_not_become_success(self):
        for value in (None, 0, 1): validate_publish_result(value)
        for value in (False, True, -1, 2, "1", 1.0):
            with self.assertRaises(CheckFailed): validate_publish_result(value)

    def test_wrong_direction_or_step_overshoot_rejected(self):
        validate_step(106, 120, -1, 25)
        validate_step(110, 95, 1, 25)
        for position, before, direction in ((90,120,-1), (100,99,-1), (95,96,1)):
            with self.assertRaises(CheckFailed): validate_step(position, before, direction, 25)

    def test_stationary_span_checks_whole_window(self):
        validate_stationary_span([44.37625,44.9125,44.37625,44.9125])
        for values in ([44.0,44.7], [44.5,44.0,45.0], [float("nan")], []):
            with self.assertRaises(CheckFailed): validate_stationary_span(values)


if __name__ == "__main__":
    unittest.main()
